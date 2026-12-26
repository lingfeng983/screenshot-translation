#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地会话埋点（结构化事件日志）

一次「截图翻译 / 仅截图 / 文本翻译」记成一条事件，落成 JSONL（每行一条），
供本地统计与问题排查使用。

设计约束：
- **只记耗时、计数与结果分类，绝不记录任何文本内容**（原文、译文、密钥、
  选区图像都不进事件），事件文件本身不含隐私数据；
- 只写本地文件，不发起任何网络请求；可在设置页关闭，关闭后只保留内存态；
- 事件写入失败绝不能影响主流程（写盘异常只记一条 debug 日志）。

事件字段（固定部分）：
    ts            ISO8601 本地时间
    session_id    8 位随机串，串联同一次会话的多阶段
    kind          translate / capture / text
    outcome       success / empty / ocr_failed / translate_failed /
                  canceled / closed / timeout / submit_failed / abandoned
    close_reason  遮罩如何结束：result_closed / copied / canceled / destroyed
    stages        {阶段名: 毫秒}，如 overlay/select/ocr/translate/render
    counters      {动作名: 次数}，如 copy_text/save_image/pin/retry/retranslate
    fields        其它标量字段（blocks、translated、cache_hit、served_by …）
"""

import json
import logging
import os
import random
import string
import threading
import time
from datetime import datetime, timedelta

from . import app_paths

logger = logging.getLogger('screenshot-translation')

EVENTS_FILE_NAME = 'events.jsonl'
# 单文件上限：超过就滚成 .1，避免无限增长（事件行很短，2MB 足够放十几万条）
_MAX_BYTES = 2 * 1024 * 1024

_write_lock = threading.Lock()
_enabled = True
# 测试与多实例场景下可整体重定向事件文件
_path_override = None


# ---- 开关与路径 ----

def set_enabled(enabled):
    """全局开关（由配置加载/设置页保存时同步）"""
    global _enabled
    _enabled = bool(enabled)


def is_enabled():
    """当前是否写盘"""
    return _enabled


def set_path(path):
    """重定向事件文件路径（测试用；传 None 恢复默认）"""
    global _path_override
    _path_override = path


def events_path():
    """事件文件路径"""
    if _path_override:
        return _path_override
    return os.path.join(app_paths.data_dir(), EVENTS_FILE_NAME)


# ---- 会话 ----

class Session:
    """
    一次会话的埋点上下文

    用法::

        s = telemetry.start_session('translate')
        s.begin('ocr')
        ...
        s.end('ocr')
        s.count('copy_text')
        s.finish('success', blocks=12)

    finish() 只能生效一次：遮罩关闭、复制后自动收起、超时复位等路径都可能
    结束同一个会话，重复调用不会写两条事件。
    """

    __slots__ = ('session_id', 'kind', 'started_at', '_stages', '_open',
                 '_counters', '_fields', '_finished', '_lock', 'outcome',
                 'close_reason')

    @property
    def finished(self):
        """会话是否已经收尾（幂等 finish 的对外可读状态）"""
        return self._finished

    def __init__(self, kind, session_id, **fields):
        self.session_id = session_id
        self.kind = kind
        self.started_at = time.monotonic()
        self._stages = {}
        self._open = {}
        self._counters = {}
        self._fields = {}
        self._finished = False
        self._lock = threading.Lock()
        self.outcome = None
        self.close_reason = None
        self.set(**fields)

    # -- 阶段计时 --
    def begin(self, stage):
        """开始计时一个阶段（同阶段重复 begin 保留第一次）"""
        with self._lock:
            self._open.setdefault(stage, time.monotonic())

    def end(self, stage):
        """结束计时并累加到该阶段（多次调用累加，支持重试/重译）"""
        with self._lock:
            started = self._open.pop(stage, None)
            if started is None:
                return
            elapsed = int((time.monotonic() - started) * 1000)
            self._stages[stage] = self._stages.get(stage, 0) + max(0, elapsed)

    # -- 计数与字段 --
    def count(self, name, step=1):
        """动作计数（copy_text / save_image / pin / retry …）"""
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + step

    def set(self, **fields):
        """写入标量字段；None 值会被忽略（未采集到不等于 0）"""
        with self._lock:
            for key, value in fields.items():
                if value is None:
                    continue
                self._fields[key] = value

    def mark_outcome(self, outcome):
        """先记下结果分类，稍后 finish() 时即便没带 outcome 也不会丢"""
        with self._lock:
            if outcome:
                self.outcome = outcome

    def snapshot(self):
        """当前事件的字典形态（不落盘，用于测试与内存统计）"""
        with self._lock:
            return {
                'session_id': self.session_id,
                'kind': self.kind,
                'outcome': self.outcome,
                'close_reason': self.close_reason,
                'stages': dict(self._stages),
                'counters': dict(self._counters),
                'fields': dict(self._fields),
                'duration_ms': int((time.monotonic() - self.started_at) * 1000),
            }

    def finish(self, outcome=None, close_reason=None, **fields):
        """
        结束会话并写盘（幂等）

        Args:
            outcome (str 或 None): 结果分类；None 时沿用 mark_outcome 记下的值
            close_reason (str 或 None): 遮罩/窗口如何结束
            **fields: 结束这一刻才知道的字段
        """
        with self._lock:
            if self._finished:
                return None
            self._finished = True
            if outcome:
                self.outcome = outcome
            if close_reason:
                self.close_reason = close_reason
            for key, value in fields.items():
                if value is not None:
                    self._fields[key] = value
            # 还没 end 的阶段按当前时刻收尾，避免丢一段耗时
            now = time.monotonic()
            for stage, started in list(self._open.items()):
                self._stages[stage] = self._stages.get(stage, 0) + int(
                    max(0, now - started) * 1000)
            self._open.clear()

        event = self.snapshot()
        event['ts'] = datetime.now().isoformat(timespec='seconds')
        _write_event(event)
        return event


class NullSession(Session):
    """关闭埋点时使用的会话：照常计时（内存态），只是不落盘"""

    def finish(self, outcome=None, close_reason=None, **fields):
        with self._lock:
            if self._finished:
                return None
            self._finished = True
            if outcome:
                self.outcome = outcome
            if close_reason:
                self.close_reason = close_reason
            for key, value in fields.items():
                if value is not None:
                    self._fields[key] = value
        return None


def new_session_id():
    """8 位小写字母数字会话号"""
    alphabet = string.ascii_lowercase + string.digits
    return ''.join(random.choice(alphabet) for _ in range(8))


def start_session(kind, **fields):
    """
    开始一次会话

    Args:
        kind (str): translate / capture / text
        **fields: 会话一开始就已知的字段（如 capture_only、preset、screens）

    Returns:
        Session: 埋点关闭时返回 NullSession（接口一致，只是 finish 不写盘）
    """
    session_id = new_session_id()
    cls = Session if _enabled else NullSession
    return cls(kind, session_id, **fields)


def record_event(name, **fields):
    """
    记录一条一次性事件（不属于任何会话），如 hotkey_conflict、update_installed

    Args:
        name (str): 事件名
        **fields: 标量字段（同样禁止放文本内容）
    """
    if not _enabled:
        return None
    event = {
        'ts': datetime.now().isoformat(timespec='seconds'),
        'event': name,
    }
    for key, value in fields.items():
        if value is not None:
            event[key] = value
    _write_event(event)
    return event


# ---- 落盘 ----

def _write_event(event):
    """追加一行 JSON；任何失败都只记 debug，绝不影响主流程"""
    if not _enabled:
        return
    try:
        line = json.dumps(event, ensure_ascii=False, separators=(',', ':'))
    except (TypeError, ValueError) as e:
        logger.debug(f"埋点事件序列化失败，已丢弃: {e}")
        return
    path = events_path()
    try:
        with _write_lock:
            _rotate_if_needed(path)
            with open(path, 'a', encoding='utf-8') as handle:
                handle.write(line + '\n')
    except OSError as e:
        logger.debug(f"埋点事件写入失败: {e}")


def _rotate_if_needed(path):
    """超过上限时把旧文件滚成 .1（只保留一代，埋点不是账本）"""
    try:
        if os.path.getsize(path) < _MAX_BYTES:
            return
    except OSError:
        return
    try:
        os.replace(path, path + '.1')
    except OSError as e:
        logger.debug(f"埋点事件文件轮转失败: {e}")


# ---- 读取与汇总 ----

def load_events(days=None, path=None):
    """
    读取事件（坏行跳过）

    Args:
        days (int 或 None): 只取最近 N 天；None 取全部
        path (str 或 None): 指定文件；None 用当前事件文件

    Returns:
        list[dict]: 事件列表（按文件顺序）
    """
    target = path or events_path()
    if not os.path.exists(target):
        return []
    cutoff = None
    if days:
        cutoff = datetime.now() - timedelta(days=days)
    events = []
    try:
        with open(target, 'r', encoding='utf-8') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if cutoff is not None:
                    stamp = event.get('ts')
                    try:
                        when = datetime.fromisoformat(stamp)
                    except (TypeError, ValueError):
                        continue
                    if when < cutoff:
                        continue
                events.append(event)
    except OSError as e:
        logger.debug(f"读取埋点事件失败: {e}")
    return events


def clear_events(path=None):
    """
    清空事件文件（设置页「清空使用统计」）

    Returns:
        bool: 是否删除成功（含文件本来就不存在）
    """
    target = path or events_path()
    try:
        if os.path.exists(target):
            os.remove(target)
        return True
    except OSError as e:
        logger.warning(f"清空埋点事件失败: {e}")
        return False


def _percentile(values, ratio):
    """最近秩百分位（values 需已排序）"""
    if not values:
        return None
    index = min(len(values) - 1, max(0, int(round(len(values) * ratio)) - 1))
    return values[index]


def summarize(events=None, days=None):
    """
    汇总统计，供设置页「使用统计」与报告使用

    Args:
        events (list[dict] 或 None): 传入事件列表；None 时按 days 读取
        days (int 或 None): events 为 None 时读取最近 N 天

    Returns:
        dict: 会话数、结果分布、阶段耗时分位、动作计数、缓存命中率等
    """
    if events is None:
        events = load_events(days=days)

    sessions = [e for e in events if e.get('kind')]
    one_off = [e for e in events if not e.get('kind')]

    outcomes = {}
    kinds = {}
    stage_values = {}
    counters = {}
    durations = []
    cache_hits = 0
    cache_total = 0
    blocks_total = 0

    for event in sessions:
        kind = event.get('kind')
        kinds[kind] = kinds.get(kind, 0) + 1
        outcome = event.get('outcome') or 'unknown'
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        for stage, ms in (event.get('stages') or {}).items():
            if isinstance(ms, (int, float)):
                stage_values.setdefault(stage, []).append(ms)
        for name, value in (event.get('counters') or {}).items():
            if isinstance(value, (int, float)):
                counters[name] = counters.get(name, 0) + value
        if isinstance(event.get('duration_ms'), (int, float)):
            durations.append(event['duration_ms'])
        fields = event.get('fields') or {}
        if 'cache_hit' in fields:
            cache_total += 1
            if fields.get('cache_hit'):
                cache_hits += 1
        if isinstance(fields.get('blocks'), int):
            blocks_total += fields['blocks']

    def stats(values):
        if not values:
            return None
        ordered = sorted(values)
        return {
            'count': len(ordered),
            'avg_ms': int(sum(ordered) / len(ordered)),
            'p50_ms': int(_percentile(ordered, 0.5)),
            'p90_ms': int(_percentile(ordered, 0.9)),
            'max_ms': int(ordered[-1]),
        }

    stage_stats = {name: stats(values) for name, values in stage_values.items()}
    total = len(sessions)
    success = outcomes.get('success', 0)

    return {
        'sessions': total,
        'kinds': kinds,
        'outcomes': outcomes,
        'success_rate': (round(success / total, 4) if total else None),
        'stages': stage_stats,
        'counters': counters,
        'session_duration': stats(durations),
        'cache_hit_rate': (round(cache_hits / cache_total, 4)
                           if cache_total else None),
        'blocks_total': blocks_total,
        'events': len(one_off),
        'event_names': sorted({e.get('event') for e in one_off if e.get('event')}),
    }


def format_summary(summary):
    """把 summarize() 的结果渲染成给用户看的多行文本"""
    if not summary or not summary.get('sessions'):
        return '暂无使用记录'
    lines = [f"会话数：{summary['sessions']}"]
    kinds = summary.get('kinds') or {}
    if kinds:
        parts = []
        names = {'translate': '截图翻译', 'capture': '仅截图', 'text': '文本翻译'}
        for key, value in sorted(kinds.items()):
            parts.append(f"{names.get(key, key)} {value}")
        lines.append('类型：' + ' · '.join(parts))
    rate = summary.get('success_rate')
    if rate is not None:
        lines.append(f"成功率：{rate * 100:.1f}%")
    stages = summary.get('stages') or {}
    for stage, label in (('ocr', '识别'), ('translate', '翻译')):
        stat = stages.get(stage)
        if stat:
            lines.append(
                f"{label}耗时：平均 {stat['avg_ms']}ms · "
                f"P90 {stat['p90_ms']}ms · 最大 {stat['max_ms']}ms")
    cache = summary.get('cache_hit_rate')
    if cache is not None:
        lines.append(f"缓存命中率：{cache * 100:.1f}%")
    counters = summary.get('counters') or {}
    if counters:
        labels = {
            'copy_text': '提取文本', 'copy_image': '复制图片',
            'save_image': '保存图片', 'pin': '钉住', 'retry': '重试',
            'retranslate': '重译', 'mode_switch': '切换模式',
            'scroll_capture': '长截图', 'capture_ocr': '取字',
        }
        parts = [f"{labels.get(k, k)} {v}" for k, v in sorted(counters.items())]
        lines.append('动作：' + ' · '.join(parts))
    return '\n'.join(lines)
