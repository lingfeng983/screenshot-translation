#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地埋点（managers/telemetry.py）与接入点测试

覆盖：会话计时/计数/幂等收尾、开关关闭时不落盘、事件读写与汇总、
翻译 stats 回填、遮罩关闭原因分类、快捷键冲突只上报一次。
"""

import json
import os

import pytest

from managers import telemetry


@pytest.fixture
def events_file(tmp_path, monkeypatch):
    """把事件文件重定向到临时目录，并恢复全局开关"""
    path = str(tmp_path / 'events.jsonl')
    monkeypatch.setattr(telemetry, '_path_override', path)
    monkeypatch.setattr(telemetry, '_enabled', True)
    yield path
    telemetry.set_path(None)
    telemetry.set_enabled(True)


# ---- 会话基础行为 ----

def test_session_records_stages_counters_and_fields(events_file):
    session = telemetry.start_session('translate', preset='interactive')
    session.begin('ocr')
    session.end('ocr')
    session.begin('translate')
    session.end('translate')
    session.count('copy_text')
    session.count('copy_text')
    session.set(blocks=12, cache_hit=False)

    event = session.finish('success', close_reason='result_closed')

    assert event['kind'] == 'translate'
    assert event['outcome'] == 'success'
    assert event['close_reason'] == 'result_closed'
    assert event['counters']['copy_text'] == 2
    assert event['fields']['blocks'] == 12
    assert set(event['stages']) == {'ocr', 'translate'}
    assert event['fields']['preset'] == 'interactive'

    with open(events_file, encoding='utf-8') as handle:
        lines = [line for line in handle if line.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])['session_id'] == session.session_id


def test_finish_is_idempotent(events_file):
    session = telemetry.start_session('capture')
    assert session.finish('success', close_reason='copied') is not None
    # 遮罩关闭后管理器还会兜底收一次：不能写第二条
    assert session.finish('abandoned', close_reason='destroyed') is None
    assert session.finished is True

    with open(events_file, encoding='utf-8') as handle:
        assert len([line for line in handle if line.strip()]) == 1


def test_open_stage_is_closed_on_finish(events_file):
    """没 end 的阶段按收尾时刻补上耗时，不能丢一段"""
    session = telemetry.start_session('translate')
    session.begin('ocr')
    event = session.finish('canceled')
    assert 'ocr' in event['stages']


def test_mark_outcome_survives_finish_without_outcome(events_file):
    session = telemetry.start_session('translate')
    session.mark_outcome('empty')
    event = session.finish(close_reason='result_closed')
    assert event['outcome'] == 'empty'


def test_set_ignores_none_fields(events_file):
    session = telemetry.start_session('translate')
    session.set(cache_hit=None, blocks=3)
    event = session.finish('success')
    assert 'cache_hit' not in event['fields']
    assert event['fields']['blocks'] == 3


def test_disabled_session_writes_nothing(events_file, monkeypatch):
    monkeypatch.setattr(telemetry, '_enabled', False)
    session = telemetry.start_session('translate')
    session.begin('ocr')
    session.end('ocr')
    assert session.finish('success') is None
    assert not os.path.exists(events_file)


def test_record_event(events_file):
    telemetry.record_event('hotkey_conflict', action='translate', hotkey='alt+z')
    with open(events_file, encoding='utf-8') as handle:
        event = json.loads(handle.readline())
    assert event['event'] == 'hotkey_conflict'
    assert event['hotkey'] == 'alt+z'


def test_record_event_skipped_when_disabled(events_file, monkeypatch):
    monkeypatch.setattr(telemetry, '_enabled', False)
    assert telemetry.record_event('hotkey_conflict') is None
    assert not os.path.exists(events_file)


# ---- 读取与汇总 ----

def test_load_events_skips_bad_lines(events_file):
    session = telemetry.start_session('text')
    session.finish('success')
    with open(events_file, 'a', encoding='utf-8') as handle:
        handle.write('这不是 JSON\n')
        handle.write('{"kind": "translate"}\n')
        handle.write('[1, 2]\n')

    events = telemetry.load_events()
    assert len(events) == 2
    assert {e.get('kind') for e in events} == {'text', 'translate'}


def test_load_events_missing_file(tmp_path):
    assert telemetry.load_events(path=str(tmp_path / 'nope.jsonl')) == []


def test_summarize_counts_outcomes_and_stages(events_file):
    for outcome, blocks in (('success', 10), ('success', 5), ('empty', 0)):
        session = telemetry.start_session('translate')
        session.begin('ocr')
        session.end('ocr')
        session.set(blocks=blocks, cache_hit=(outcome == 'empty'))
        session.count('copy_text') if outcome == 'success' else None
        session.finish(outcome)

    summary = telemetry.summarize()
    assert summary['sessions'] == 3
    assert summary['outcomes']['success'] == 2
    assert summary['outcomes']['empty'] == 1
    assert summary['success_rate'] == pytest.approx(2 / 3, abs=1e-3)
    assert summary['stages']['ocr']['count'] == 3
    assert summary['counters']['copy_text'] == 2
    assert summary['cache_hit_rate'] == pytest.approx(1 / 3, abs=1e-3)
    assert summary['blocks_total'] == 15


def test_summarize_empty_is_safe():
    summary = telemetry.summarize([])
    assert summary['sessions'] == 0
    assert summary['success_rate'] is None
    assert telemetry.format_summary(summary) == '暂无使用记录'


def test_format_summary_contains_key_metrics(events_file):
    session = telemetry.start_session('translate')
    session.begin('ocr')
    session.end('ocr')
    session.count('copy_text')
    session.finish('success')
    text = telemetry.format_summary(telemetry.summarize())
    assert '会话数：1' in text
    assert '成功率' in text
    assert '识别耗时' in text
    assert '提取文本' in text


def test_clear_events(events_file):
    session = telemetry.start_session('text')
    session.finish('success')
    assert telemetry.clear_events() is True
    assert telemetry.load_events() == []


def test_events_never_contain_text_content(events_file):
    """埋点只放标量：字段里出现长文本就说明有内容泄漏进事件文件"""
    session = telemetry.start_session('translate')
    session.set(blocks=3, served_by='edge_free')
    event = session.finish('success')
    serialized = json.dumps(event, ensure_ascii=False)
    assert '原文' not in serialized
    for value in event['fields'].values():
        assert isinstance(value, (int, float, bool, str))
        if isinstance(value, str):
            assert len(value) <= 40


# ---- 翻译链路 stats 回填 ----

def test_perform_translation_fills_stats_on_cache_hit(monkeypatch):
    from managers.translation import TranslationManager

    manager = TranslationManager(config_manager=None)
    monkeypatch.setattr(manager, '_get_cached', lambda text, lang=None: '缓存译文')
    stats = {}
    result = manager.perform_translation('hello', stats=stats)
    assert result == '缓存译文'
    assert stats['cache_hit'] is True
    assert stats['served_by'] == 'cache'
    assert stats['failed'] is False


def test_perform_translation_fills_stats_on_failure(monkeypatch):
    from managers.translation import TranslationManager

    manager = TranslationManager(config_manager=None)
    monkeypatch.setattr(
        manager, '_dispatch_with_serving',
        lambda text, lang, deadline=None, cancel_event=None:
            ('[翻译失败] hello', None))
    stats = {}
    manager.perform_translation('hello', stats=stats)
    assert stats['cache_hit'] is False
    assert stats['served_by'] is None
    assert stats['failed'] is True


def test_perform_translation_without_stats_is_unchanged(monkeypatch):
    from managers.translation import TranslationManager

    manager = TranslationManager(config_manager=None)
    monkeypatch.setattr(manager, '_get_cached', lambda text, lang=None: '缓存译文')
    assert manager.perform_translation('hello') == '缓存译文'


# ---- 配置开关 ----

def test_config_telemetry_defaults_and_setter(tmp_path):
    from config import ConfigManager

    manager = ConfigManager(config_file=str(tmp_path / 'config.ini'))
    assert manager.is_telemetry_enabled() is True
    manager.set_telemetry_enabled(False)
    assert manager.is_telemetry_enabled() is False

    reloaded = ConfigManager(config_file=str(tmp_path / 'config.ini'))
    assert reloaded.is_telemetry_enabled() is False


def test_config_telemetry_bad_value_falls_back(tmp_path):
    from config import ConfigManager

    path = tmp_path / 'config.ini'
    path.write_text('[Telemetry]\nenabled = maybe\n', encoding='utf-8')
    manager = ConfigManager(config_file=str(path))
    assert manager.is_telemetry_enabled() is True


# ---- 遮罩关闭原因分类 ----

def test_widget_cancel_before_result_marks_canceled(qapp):
    from managers.screenshot import ScreenshotWidget

    session = telemetry.start_session('translate')
    widget = ScreenshotWidget(telemetry_session=session)
    widget._cancel_screenshot()

    event = session.snapshot()
    assert event['outcome'] == 'canceled'
    assert event['close_reason'] == 'canceled'
    assert session.finished is True


def test_widget_close_after_result_marks_result_closed(qapp):
    from managers.screenshot import ScreenshotWidget

    session = telemetry.start_session('translate')
    widget = ScreenshotWidget(telemetry_session=session)
    widget._result = {'original_text': 'x'}
    widget._cancel_screenshot()

    event = session.snapshot()
    assert event['close_reason'] == 'result_closed'
    # 有结果时不该把会话改判成"取消"
    assert event['outcome'] != 'canceled'


def test_widget_without_session_still_works(qapp):
    """测试与旧调用方不传会话：必须保持可用"""
    from managers.screenshot import ScreenshotWidget

    widget = ScreenshotWidget()
    widget._cancel_screenshot()
    assert widget._telemetry.finished is True


# ---- 快捷键冲突去重 ----

def test_hotkey_conflict_reported_once(monkeypatch, events_file):
    from managers import hotkey as hotkey_module

    manager = hotkey_module.HotkeyManager(action='translate')
    manager.hotkey = 'alt+z'

    class _ConflictBackend:
        conflict = True

        def register(self, hotkey, callback):
            return False

    manager.native_backend = _ConflictBackend()

    for _ in range(3):
        manager._register_native()

    events = telemetry.load_events()
    conflicts = [e for e in events if e.get('event') == 'hotkey_conflict']
    assert len(conflicts) == 1
    assert conflicts[0]['hotkey'] == 'alt+z'
    assert conflicts[0]['action'] == 'translate'
