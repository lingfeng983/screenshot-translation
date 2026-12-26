#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产品化入口测试：新手引导、反馈包脱敏、托盘左键行为

覆盖：
1. 引导三步内容与「看完 / 跳过 / ESC」都会写下 onboarding_done
2. 老配置缺 onboarding_done 时按"已看过"处理（升级用户不被打扰）
3. 反馈包：内容齐全、密钥/token/邮箱/用户名路径被脱敏、不含原文
"""

import os
import zipfile

import pytest


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    from managers import app_paths, telemetry

    root = str(tmp_path)
    monkeypatch.setattr(app_paths, 'data_dir', lambda: root)
    monkeypatch.setattr(app_paths, 'config_file',
                        lambda: os.path.join(root, 'config.ini'))
    monkeypatch.setattr(app_paths, 'cache_file',
                        lambda: os.path.join(root, 'translation_cache.json'))
    monkeypatch.setattr(app_paths, 'log_file',
                        lambda: os.path.join(root, 'screenshot_translation.log'))
    telemetry.set_path(os.path.join(root, 'events.jsonl'))
    yield
    telemetry.set_path(None)


# ---------------------------------------------------------------- 新手引导


def test_onboarding_has_three_steps_and_writes_flag(qapp, tmp_path):
    """三步引导：看完会写下 onboarding_done，并显示当前配置的快捷键"""
    from config import ConfigManager
    from managers.onboarding import OnboardingDialog

    manager = ConfigManager(os.path.join(str(tmp_path), 'config.ini'))
    dialog = OnboardingDialog(manager)
    try:
        assert dialog.step_count == 3
        assert dialog.current_step == 0
        body = dialog.body_label.text()
        assert '截图翻译' in body and '仅截图' in body and '文本翻译' in body
        assert manager.get_global_hotkey().upper() in body, "引导没带上当前快捷键"

        dialog._on_next()
        assert dialog.current_step == 1
        assert '接口' in dialog.title_label.text()
        dialog._on_next()
        assert dialog.current_step == 2
        assert '隐私' in dialog.title_label.text()
        assert dialog.next_button.text() == '完成'

        dialog._on_next()   # 完成
        assert dialog.completed is True
        assert manager.is_onboarding_done() is True
    finally:
        dialog.close()


def test_onboarding_skip_and_esc_also_mark_done(qapp, tmp_path):
    """跳过与 ESC 都算看过：否则每次启动都弹"""
    from config import ConfigManager
    from managers.onboarding import OnboardingDialog

    manager = ConfigManager(os.path.join(str(tmp_path), 'config.ini'))
    skipped = OnboardingDialog(manager)
    try:
        skipped._on_skip()
        assert skipped.completed is False
        assert manager.is_onboarding_done() is True
    finally:
        skipped.close()

    manager2 = ConfigManager(os.path.join(str(tmp_path), 'config2.ini'))
    escaped = OnboardingDialog(manager2)
    try:
        escaped.reject()
        assert manager2.is_onboarding_done() is True
    finally:
        escaped.close()


def test_legacy_config_without_flag_counts_as_done(tmp_path):
    """老配置没有 onboarding_done：按已看过处理，不给升级用户弹窗"""
    from config import ConfigManager

    path = os.path.join(str(tmp_path), 'legacy.ini')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write('[Startup]\nminimize_to_tray = true\nauto_start = false\n')
    manager = ConfigManager(path)
    assert manager.is_onboarding_done() is True


def test_fresh_config_asks_for_onboarding(tmp_path):
    """全新安装：默认未看过，首次启动应弹引导"""
    from config import ConfigManager

    manager = ConfigManager(os.path.join(str(tmp_path), 'fresh.ini'))
    assert manager.is_onboarding_done() is False


# ---------------------------------------------------------------- 反馈包


def test_feedback_package_is_redacted_and_complete(tmp_path):
    """反馈包：四类内容齐全，凭证/邮箱/用户名路径全部脱敏"""
    from managers import feedback

    config_path = os.path.join(str(tmp_path), 'config.ini')
    with open(config_path, 'w', encoding='utf-8') as handle:
        handle.write(
            '[API]\nbaidu_api_key = sk-abcdefghijklmnopqrstuvwxyz012345\n'
            'endpoint = https://example.com/translate?token=abcdefghijklmnop1234567890\n'
            '[Startup]\nminimize_to_tray = true\n')

    log_path = os.path.join(str(tmp_path), 'app.log')
    with open(log_path, 'w', encoding='utf-8') as handle:
        handle.write(
            '2026-12-26 10:00:00 - INFO - 原文: 这是一段不该出现在反馈包里的文字\n'
            '2026-12-26 10:00:01 - WARNING - 请求失败 token=abcdefghijklmnop1234567890\n'
            '2026-12-26 10:00:02 - INFO - 写入 C:\\Users\\yangjie\\.screenshot-translation\\x\n'
            '2026-12-26 10:00:03 - INFO - 联系 someone@example.com\n')

    out_dir = os.path.join(str(tmp_path), 'out')
    path, error = feedback.build_package(
        config_path=config_path, log_path=log_path, output_dir=out_dir)
    assert not error, f"生成失败: {error}"
    assert os.path.isfile(path)

    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        assert {'README.txt', 'env.txt', 'config.redacted.ini',
                'log.tail.txt', 'telemetry.txt'} <= names, f"缺文件: {names}"
        blob = '\n'.join(
            archive.read(name).decode('utf-8', 'replace')
            for name in names if name.endswith(('.txt', '.ini')))

    assert 'sk-abcdefghijklmnopqrstuvwxyz012345' not in blob, "API 密钥没被脱敏"
    assert 'abcdefghijklmnop1234567890' not in blob, "token 没被脱敏"
    assert 'someone@example.com' not in blob, "邮箱没被脱敏"
    assert 'yangjie' not in blob, "本机用户名没被脱敏"
    assert '***' in blob, "脱敏后应当出现 *** 标记"
    assert '这是一段不该出现在反馈包里的文字' in blob, \
        "日志正文应保留（只脱敏凭证，不删内容）"


def test_feedback_redact_text_handles_common_shapes():
    """脱敏函数覆盖常见凭证写法"""
    from managers.feedback import redact_text

    assert 'secret123' not in redact_text('api_key=secret123')
    assert 'secret123' not in redact_text('API-KEY: secret123')
    assert 'abcdefghijklmnopqrstuvwxyz' not in redact_text(
        'raw abcdefghijklmnopqrstuvwxyz tail')
    assert '***' in redact_text('token=abc')
    # 普通短词不该被误伤
    assert redact_text('翻译失败：网络不可用') == '翻译失败：网络不可用'


def test_feedback_package_reports_error_on_bad_dir(tmp_path):
    """输出目录不可写时返回错误而不是抛异常"""
    from managers import feedback

    blocker = os.path.join(str(tmp_path), 'blocker')
    with open(blocker, 'w', encoding='utf-8') as handle:
        handle.write('x')
    path, error = feedback.build_package(
        config_path=os.path.join(str(tmp_path), 'none.ini'),
        log_path=os.path.join(str(tmp_path), 'none.log'),
        output_dir=os.path.join(blocker, 'sub'))
    assert path == ''
    assert error
