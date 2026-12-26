#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
失败态操作条

识别/翻译失败时，原来的实现把结果工具条整个收起，用户只剩「按 R 重试 /
ESC 退出」两个键盘动作——网络抖一下，连"把原文拷走""把原图存下来"都做不到。

这条操作条专门补这个缺口：失败时给出可点击的重试，以及仍然可用的兜底动作
（复制原文 / 复制原图 / 保存原图）。按钮一律用文字而不是图标：失败态下用户
要的是"一眼看懂现在能干什么"，不是猜图标。

用真实 QPushButton，命中测试与键盘可达性交给 Qt；不抢焦点，避免遮罩失活。
"""

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QPushButton, QWidget

# 与结果工具条同高，摆在同一位置，视觉上不跳
TOOLBAR_HEIGHT = 34

_TOOLBAR_QSS = """
QWidget#FailureToolbar {
    background-color: rgba(35, 38, 41, 250);
    border: 1px solid #4a3a3a;
    border-radius: 8px;
}
QPushButton {
    background: transparent;
    border: none;
    color: #e8e8e8;
    padding: 4px 9px;
    border-radius: 6px;
    font-size: 12px;
}
QPushButton:hover { background-color: #2d2f33; }
QPushButton:pressed { background-color: #3c3f44; }
QPushButton:disabled { color: #6b7078; }
QPushButton#retryButton { color: #ffffff; background-color: #3b82f6; }
QPushButton#retryButton:hover { background-color: #4b90f7; }
QPushButton#retryButton:pressed { background-color: #2f6fd6; }
"""


class FailureToolbar(QWidget):
    """失败态操作条：把用户意图转成信号，不直接碰截图流程"""

    retry_clicked = pyqtSignal()
    copy_text_clicked = pyqtSignal()
    copy_image_clicked = pyqtSignal()
    save_image_clicked = pyqtSignal()
    close_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('FailureToolbar')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(_TOOLBAR_QSS)
        self.setFixedHeight(TOOLBAR_HEIGHT)
        self.setFocusPolicy(Qt.NoFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)

        self.retry_button = self._make_button('重试', 'retryButton')
        self.retry_button.setToolTip('重新识别并翻译（快捷键 R）')
        self.retry_button.clicked.connect(self.retry_clicked.emit)
        layout.addWidget(self.retry_button)

        layout.addSpacing(6)

        self.copy_text_button = self._make_button('复制原文')
        self.copy_text_button.setToolTip('把已识别出的原文复制到剪贴板')
        self.copy_text_button.clicked.connect(self.copy_text_clicked.emit)
        layout.addWidget(self.copy_text_button)

        self.copy_image_button = self._make_button('复制原图')
        self.copy_image_button.setToolTip('把选区原图复制到剪贴板')
        self.copy_image_button.clicked.connect(self.copy_image_clicked.emit)
        layout.addWidget(self.copy_image_button)

        self.save_image_button = self._make_button('保存原图')
        self.save_image_button.setToolTip('把选区原图存成 PNG')
        self.save_image_button.clicked.connect(self.save_image_clicked.emit)
        layout.addWidget(self.save_image_button)

        layout.addSpacing(4)

        self.close_button = self._make_button('关闭')
        self.close_button.setToolTip('关闭遮罩（快捷键 ESC）')
        self.close_button.clicked.connect(self.close_clicked.emit)
        layout.addWidget(self.close_button)

        # 宽度不够时先收"保存原图"，重试/关闭永远留着
        self._trimmable = [self.save_image_button]
        self.set_capabilities(text=False, image=False)

    def _make_button(self, text, object_name=None):
        button = QPushButton(text, self)
        if object_name:
            button.setObjectName(object_name)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def set_capabilities(self, text=False, image=False):
        """
        按当前失败现场启用兜底动作

        Args:
            text (bool): 是否有可复制的原文（OCR 成功、只是翻译失败）
            image (bool): 是否有可导出的选区原图
        """
        self.copy_text_button.setEnabled(bool(text))
        self.copy_image_button.setEnabled(bool(image))
        self.save_image_button.setEnabled(bool(image))

    def fit_width(self, max_width):
        """宽度受限时按精简顺序隐藏次要按钮，返回调整后的宽度"""
        for widget in self._trimmable:
            widget.setVisible(True)
        for widget in self._trimmable:
            if self.sizeHint().width() <= max_width:
                break
            widget.setVisible(False)
        return self.sizeHint().width()

    def preferred_width(self):
        """当前内容需要的宽度"""
        return self.sizeHint().width()
