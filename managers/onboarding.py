#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
首次运行三步引导

新装用户面对的是"托盘里多了个图标，然后呢"：快捷键是什么、要不要配 API、
数据会不会上传，这三件事如果不主动讲，用户要么去翻 README，要么直接放弃。

引导只做三屏，每屏一个结论：
1. 怎么用（三种入口 + 当前快捷键）
2. 翻译接口（默认免配置，可换）
3. 隐私与统计（识别本地、翻译联网、统计只写本机）

看完或点「跳过」都会写下 onboarding_done，之后不再自动弹；托盘菜单里可以重看。
"""

import logging

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                             QVBoxLayout, QWidget)

logger = logging.getLogger('screenshot-translation')

_DIALOG_QSS = """
QDialog#onboardingDialog {
    background-color: #ffffff;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
}
QDialog#onboardingDialog QLabel {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
}
QLabel#onboardingTitle { font-size: 18px; font-weight: 600; color: #1f2328; }
QLabel#onboardingStep { color: #6b7280; font-size: 12px; }
QLabel#onboardingBody { color: #24292f; font-size: 13px; line-height: 1.6; }
QPushButton {
    padding: 6px 16px;
    border-radius: 6px;
    border: 1px solid #d0d7de;
    background-color: #f6f8fa;
    color: #1f2328;
}
QPushButton:hover { background-color: #eef2f6; border-color: #9aa4b2; }
QPushButton#primary {
    background-color: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#primary:hover { background-color: #1d4ed8; border-color: #1d4ed8; }
QPushButton#primary:pressed { background-color: #1e40af; }
"""


class OnboardingDialog(QDialog):
    """三步上手引导（看完/跳过都算完成）"""

    def __init__(self, config_manager=None, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.setObjectName('onboardingDialog')
        self.setWindowTitle('截图翻译 · 三步上手')
        self.setStyleSheet(_DIALOG_QSS)
        self.setMinimumWidth(520)
        self._index = 0
        self._marked = False
        self.completed = False
        self._steps = self._build_steps()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(10)

        self.step_label = QLabel(self)
        self.step_label.setObjectName('onboardingStep')
        layout.addWidget(self.step_label)

        self.title_label = QLabel(self)
        self.title_label.setObjectName('onboardingTitle')
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.body_label = QLabel(self)
        self.body_label.setObjectName('onboardingBody')
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.RichText)
        self.body_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.body_label, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.skip_button = QPushButton('跳过', self)
        self.skip_button.clicked.connect(self._on_skip)
        buttons.addWidget(self.skip_button)
        buttons.addStretch()
        self.prev_button = QPushButton('上一步', self)
        self.prev_button.clicked.connect(self._on_prev)
        buttons.addWidget(self.prev_button)
        self.next_button = QPushButton('下一步', self)
        self.next_button.setObjectName('primary')
        self.next_button.clicked.connect(self._on_next)
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)

        self._render()

    # ---- 内容 ----

    def _hotkey(self, getter_name, fallback):
        """读当前配置里的快捷键；读不到就用兜底文案"""
        manager = self.config_manager
        getter = getattr(manager, getter_name, None) if manager else None
        try:
            value = (getter() or '').strip() if getter else ''
        except Exception:
            value = ''
        return value.upper() or fallback

    def _build_steps(self):
        translate_key = self._hotkey('get_global_hotkey', 'CTRL+ALT+Z')
        capture_key = self._hotkey('get_capture_hotkey', 'CTRL+ALT+X')
        text_key = self._hotkey('get_translate_hotkey', 'CTRL+ALT+T')

        return [
            {
                'title': '① 怎么用：按快捷键，框选，看译文',
                'body': (
                    f'<p><b>{translate_key}</b>　截图翻译：框选一块区域，原文就地换成译文。</p>'
                    f'<p><b>{capture_key}</b>　仅截图：框选后进入标注/取字/长截图编辑态，不联网。</p>'
                    f'<p><b>{text_key}</b>　文本翻译：直接粘贴文字看译文。</p>'
                    '<p>左键点托盘图标 = 截图翻译；右键是完整菜单。<br>'
                    '结果态下可以拖边框重新取景、滚轮切换原文/双语/译文，'
                    '<b>ESC</b> 关闭，<b>Ctrl+C</b> 复制，<b>P</b> 钉到屏幕上。</p>'
                    '<p>快捷键随时可以在「设置 → 快捷键」里改。</p>'),
            },
            {
                'title': '② 翻译接口：装完即用，想换再换',
                'body': (
                    '<p>默认使用<b>免配置的免费接口</b>，不需要注册、不需要填密钥，'
                    '装完就能翻译。</p>'
                    '<p>如果免费接口不稳定或你想要更快的响应，可以在'
                    '「设置 → 常用」里换成百度 / 有道 / 必应 / LibreTranslate，'
                    '填好密钥后点「测试翻译」确认可用再保存。</p>'
                    '<p>识别（OCR）这一步<b>永远在本地完成</b>，换接口只影响翻译。</p>'),
            },
            {
                'title': '③ 隐私与统计：哪些联网、哪些不联网',
                'body': (
                    '<p><b>不联网</b>：截图、识别、标注、长截图、保存图片。</p>'
                    '<p><b>会联网</b>：只有翻译这一步（把识别出的文字发给当前翻译接口）。</p>'
                    '<p><b>本地使用统计</b>：程序会记录每次使用的耗时与成功与否，'
                    '只写在本机文件里，<b>不含任何文字内容、也不上传</b>；'
                    '可以在「设置 → 隐私」里随时关闭或清空。</p>'
                    '<p>翻译缓存默认开启（加速重复内容），同样只在本机，'
                    '可以在「设置 → 隐私」里关闭并一键清空。</p>'),
            },
        ]

    # ---- 交互 ----

    def _render(self):
        """按当前步骤刷新文案与按钮状态"""
        total = len(self._steps)
        step = self._steps[self._index]
        self.step_label.setText(f'第 {self._index + 1} 步 / 共 {total} 步')
        self.title_label.setText(step['title'])
        self.body_label.setText(step['body'])
        self.prev_button.setEnabled(self._index > 0)
        self.next_button.setText('完成' if self._index == total - 1 else '下一步')

    def _on_prev(self):
        if self._index > 0:
            self._index -= 1
            self._render()

    def _on_next(self):
        if self._index >= len(self._steps) - 1:
            self._finish(completed=True)
            return
        self._index += 1
        self._render()

    def _on_skip(self):
        self._finish(completed=False)

    def _mark_done(self):
        """写下"已看过"（幂等）：看完、跳过、按 ESC、直接关窗口都算看过"""
        if self._marked:
            return
        self._marked = True
        manager = self.config_manager
        setter = getattr(manager, 'set_onboarding_done', None) if manager else None
        if setter is None:
            return
        try:
            setter(True)
        except Exception as e:
            logger.warning(f"写入引导完成标记失败: {e}")

    def _finish(self, completed):
        """结束引导：标记已看过并关闭"""
        self.completed = completed
        self._mark_done()
        logger.info("新手引导结束（%s）", '看完' if completed else '跳过')
        self.accept()

    def reject(self):
        """按 ESC 也算看过：否则每次启动都弹，比不弹更烦"""
        self.completed = False
        self._mark_done()
        super().reject()

    def closeEvent(self, event):
        """直接关窗口同样标记已看过"""
        self._mark_done()
        super().closeEvent(event)

    @property
    def step_count(self):
        return len(self._steps)

    @property
    def current_step(self):
        return self._index


def show_onboarding(config_manager=None, parent=None):
    """
    弹出引导并等待关闭

    Returns:
        bool: 用户是否看完了全部三步（跳过为 False，但两种情况都算"已看过"）
    """
    dialog = OnboardingDialog(config_manager, parent=parent)
    dialog.exec_()
    return bool(getattr(dialog, 'completed', False))
