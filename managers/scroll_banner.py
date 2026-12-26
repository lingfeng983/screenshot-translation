#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
手动长截图的控制横幅

从 managers/screenshot.py 拆出来的独立组件：遮罩在长截图期间必须隐藏（否则
挡滚动、还会被抓进帧里），用户因此看不到任何可点的东西，这个小横幅是唯一的
进度反馈与结束入口。

拆出来有两个原因：
1. 它与"选区/识别/翻译"主流程没有耦合，只依赖进度对象与两个 Event；
2. screenshot.py 已经接近 4000 行，再往里塞独立 UI 组件会让改动风险持续上升。

抓帧线程只写进度对象，这里用定时器读，不跨线程碰 Qt。
"""

import logging

from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                             QWidget)

from . import vector_icons

logger = logging.getLogger('screenshot-translation')


class ScrollCaptureBanner(QWidget):
    """
    手动长截图期间的控制面板：实时进度 + 完成 / 取消

    横幅放在选区之外，显示时不抢焦点（焦点要留在被滚动的窗口上，滚轮与翻页键
    才继续生效）。
    """

    _REFRESH_MS = 200

    def __init__(self, finish_event, cancel_event, progress):
        super().__init__()
        self._finish = finish_event
        self._cancel = cancel_event
        self._progress = progress
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool)
        self.setAttribute(Qt.WA_StyledBackground, True)
        # 显示时不抢焦点：焦点留在被滚动的窗口上，滚轮/翻页键才继续生效
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setStyleSheet(
            'QWidget { background: #232629; border: 1px solid #3a3d42;'
            ' border-radius: 8px; }'
            'QLabel { border: none; background: transparent; color: #e8e8e8;'
            ' font-size: 12px; }'
            'QLabel#ScrollHint { color: #9aa4b2; font-size: 11px; }'
            'QPushButton { border: 1px solid #3f4a5e; border-radius: 5px;'
            ' background: #2b303a; color: #e8e8e8; font-size: 12px;'
            ' padding: 4px 12px; }'
            'QPushButton:hover { background: #363d4a; }'
            'QPushButton#ScrollFinish { background: #3b82f6;'
            ' border-color: #3b82f6; color: #ffffff; }'
            'QPushButton#ScrollFinish:hover { background: #5a95f8; }'
            'QPushButton#ScrollAbort { color: #ff6b6b; }'
            'QPushButton#ScrollAbort:hover { background: #5a2a2e;'
            ' border-color: #7a3238; }')

        self._status = QLabel(self)
        self._hint = QLabel(self)
        self._hint.setObjectName('ScrollHint')
        self._hint.setWordWrap(False)

        finish_button = QPushButton(vector_icons.icon('check', '#ffffff'),
                                    '完成', self)
        finish_button.setObjectName('ScrollFinish')
        finish_button.setToolTip('结束长截图并复制结果（也可再按一次截图快捷键）')
        finish_button.clicked.connect(self._on_finish)
        abort_button = QPushButton(vector_icons.icon('close', '#ff6b6b'),
                                   '取消', self)
        abort_button.setObjectName('ScrollAbort')
        abort_button.setToolTip('丢弃本次长截图')
        abort_button.clicked.connect(self._on_cancel)
        for button in (finish_button, abort_button):
            button.setCursor(QCursor(Qt.PointingHandCursor))
            button.setIconSize(QSize(14, 14))

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addWidget(finish_button)
        buttons.addWidget(abort_button)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(14)
        top.addWidget(self._status)
        top.addStretch(1)
        top.addLayout(buttons)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addWidget(self._hint)

        # 文字每 200ms 变一次，宽度按最长文案顶死，免得横幅一直抖
        self._status.setMinimumWidth(self._text_width(
            self._status, '长截图（实验）  已拼接 40000 px · 400 段'))
        self._hint.setMinimumWidth(self._text_width(
            self._hint, '抓帧中断，点「完成」保留已拼接部分'))
        self._refresh()
        self.adjustSize()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(self._REFRESH_MS)

    @staticmethod
    def _text_width(label, text):
        """按样式表生效后的字体量文本宽度（没 polish 时度量偏大）"""
        label.ensurePolished()
        return label.fontMetrics().horizontalAdvance(text)

    def _refresh(self):
        state = self._progress
        if state is None:
            return
        # 「实验」二字常驻：这条路径依赖用户自己滚动，动态内容可能拼错位，
        # 提前把预期摆正，比事后解释"为什么图是歪的"便宜
        self._status.setText(
            f'长截图（实验）  已拼接 {state.height} px · {state.segments} 段')
        self._hint.setText(state.hint)

    def _stop(self, event):
        self._timer.stop()
        if event is not None:
            event.set()
        self.hide()

    def _on_finish(self):
        self._stop(self._finish)

    def _on_cancel(self):
        self._stop(self._cancel)

    def stop(self):
        """结果已回投或被外部结束：停表，不再改文案"""
        self._timer.stop()


# 旧名字：外部（测试/调试脚本）可能仍按私有名引用，保留别名
_ScrollCaptureBanner = ScrollCaptureBanner
