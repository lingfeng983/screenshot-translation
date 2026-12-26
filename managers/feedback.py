#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
问题反馈打包（脱敏）

用户报问题时最缺的是"现场"：日志、配置、环境。但这些原始文件里混着 API 密钥、
URL 里的 token、本机用户名，直接发出去等于把凭证送人。

这里做三件事：
1. 收集：日志尾部、配置、环境信息、本地使用统计摘要；
2. 脱敏：密钥/token/长随机串/邮箱/用户名路径一律替换成 ***；
3. 打包：写成一个 zip，路径告诉用户，由用户自己决定要不要发。

设计上刻意不做的事：不联网、不自动上传、不收集任何识别或翻译出来的文字
（统计摘要本身也不含文本）。
"""

import os
import platform
import re
import sys
import zipfile
from datetime import datetime

from . import app_paths, telemetry
from .provider_common import redact_url_query

import logging

logger = logging.getLogger('screenshot-translation')

MAX_LOG_LINES = 3000

# 键值型凭证：api_key=xxx / token: xxx / appid = xxx
_SECRET_KV = re.compile(
    r'(?i)\b(api[_-]?key|secret|token|access[_-]?key|app[_-]?id|appid|'
    r'password|passwd|pwd|auth)\b(\s*[=:]\s*)([^\s,;&"\']+)')
# 裸长随机串（≥24 位的 hex/base64 片段）：多半是密钥或会话号
_LONG_RANDOM = re.compile(r'\b[A-Za-z0-9_\-]{24,}\b')
_EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
_WINDOWS_USER = re.compile(r'(?i)([A-Za-z]:\\Users\\)([^\\\s]+)')
_POSIX_USER = re.compile(r'(?i)(/home/)([^/\s]+)')


def redact_text(text):
    """把一段文本里的凭证与身份信息替换掉"""
    if not text:
        return ''
    text = redact_url_query(text)
    text = _SECRET_KV.sub(lambda m: f'{m.group(1)}{m.group(2)}***', text)
    text = _EMAIL.sub('***@***', text)
    text = _WINDOWS_USER.sub(lambda m: f'{m.group(1)}***', text)
    text = _POSIX_USER.sub(lambda m: f'{m.group(1)}***', text)
    # 长随机串放最后：前面的规则已经处理掉带字段名的凭证，这里兜住裸串
    text = _LONG_RANDOM.sub('***', text)
    return text


def _tail_lines(path, limit=MAX_LOG_LINES):
    """读文件尾部若干行（文件不存在或读失败返回空串）"""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            lines = handle.readlines()
    except OSError as e:
        logger.debug(f"读取日志失败 {path}: {e}")
        return ''
    return ''.join(lines[-limit:])


def _redacted_config(config_path):
    """配置副本：整份读入后统一脱敏"""
    try:
        with open(config_path, 'r', encoding='utf-8', errors='replace') as handle:
            return redact_text(handle.read())
    except OSError as e:
        logger.debug(f"读取配置失败 {config_path}: {e}")
        return ''


def _environment():
    """环境信息：版本、Python、系统、是否打包、屏幕数量"""
    lines = [
        f"生成时间: {datetime.now().isoformat(timespec='seconds')}",
        f"程序版本: {_app_version()}",
        f"运行形态: {'打包(exe)' if getattr(sys, 'frozen', False) else '源码'}",
        f"Python: {sys.version.split()[0]}",
        f"平台: {platform.platform()}",
        f"机器架构: {platform.machine()}",
    ]
    try:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            lines.append(f"屏幕数量: {len(app.screens())}")
    except Exception:
        pass
    return '\n'.join(lines) + '\n'


def _app_version():
    """取程序版本号（读不到就写未知）"""
    try:
        from .app_version import APP_VERSION
        return str(APP_VERSION)
    except Exception:
        return '未知'


def _telemetry_summary(days=14):
    """本地使用统计摘要（不含任何文本内容）"""
    try:
        return telemetry.format_summary(telemetry.summarize(days=days))
    except Exception as e:
        logger.debug(f"汇总使用统计失败: {e}")
        return '使用统计读取失败\n'


README_TEXT = """截图翻译 · 问题反馈包

这个压缩包由程序在本机生成，用于排查问题。内容与脱敏规则：

- env.txt            运行环境（系统、Python、是否打包、屏幕数量）
- config.redacted.ini  配置副本，密钥/token/长随机串/邮箱/用户名路径已替换为 ***
- log.tail.txt       日志尾部（最多 {lines} 行），同样已脱敏
- telemetry.txt      本地使用统计摘要（耗时与成功与否，不含任何文字内容）

不包含：任何识别或翻译出来的文字、剪贴板内容、截图图片、完整日志历史。

你可以先打开看看再决定发不发；发到 issue 时请附上问题描述与复现步骤。
""".format(lines=MAX_LOG_LINES)


def build_package(config_path=None, log_path=None, output_dir=None):
    """
    生成反馈压缩包

    Args:
        config_path: 配置文件路径；None 时取默认
        log_path: 日志路径；None 时取默认
        output_dir: 输出目录；None 时写到数据目录下的 feedback/

    Returns:
        tuple[str, str]: (压缩包路径, 错误信息)；成功时错误信息为空串
    """
    config_path = config_path or app_paths.config_file()
    log_path = log_path or app_paths.log_file()
    output_dir = output_dir or os.path.join(app_paths.data_dir(), 'feedback')

    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError as e:
        return '', f'无法创建输出目录：{e}'

    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    target = os.path.join(output_dir, f'screenshot-translation-feedback-{stamp}.zip')

    try:
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('README.txt', README_TEXT)
            archive.writestr('env.txt', _environment())
            archive.writestr('config.redacted.ini', _redacted_config(config_path))
            archive.writestr('log.tail.txt',
                             redact_text(_tail_lines(log_path)))
            archive.writestr('telemetry.txt', _telemetry_summary())
    except (OSError, zipfile.BadZipFile) as e:
        logger.warning(f"生成反馈包失败: {e}")
        return '', f'写入压缩包失败：{e}'

    logger.info(f"反馈包已生成: {target}")
    return target, ''
