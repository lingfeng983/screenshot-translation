#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
浮动工具条「更多 »」溢出菜单

窄选区精简掉的按钮/下拉不再直接失联：被隐藏的按钮进菜单项（带原图标与
提示文案），被隐藏的下拉进子菜单（可直接切换选项）。
"""

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QAction, QComboBox, QMenu, QPushButton

_MENU_QSS = """
QMenu {
    background-color: #1e2430;
    color: #e5eaf2;
    border: 1px solid #333d4f;
    padding: 4px;
}
QMenu::item:selected { background-color: #3b82f6; }
QMenu::item:disabled { color: #6b7280; }
"""


def make_overflow_button(parent, on_clicked):
    """创建默认隐藏的「»」溢出按钮，由 fit_width 按需显示"""
    button = QPushButton('»', parent)
    button.setFocusPolicy(Qt.NoFocus)
    button.setCursor(Qt.PointingHandCursor)
    button.setToolTip('更多操作（窄选区被精简的功能都在这里）')
    button.setFixedSize(QSize(28, 26))
    button.clicked.connect(lambda _checked=False: on_clicked())
    button.setVisible(False)
    return button


def show_overflow_menu(anchor_widget, trimmable, labels=None):
    """弹出溢出菜单，收纳当前 _trimmable 中被隐藏的控件"""
    labels = labels or {}
    hidden = [w for w in trimmable if w.isHidden()]
    if not hidden:
        return
    menu = QMenu(anchor_widget)
    menu.setStyleSheet(_MENU_QSS)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    for widget in hidden:
        label = (labels.get(widget) or widget.toolTip()
                 or widget.text() or '选项')
        if isinstance(widget, QComboBox):
            sub = menu.addMenu(label)
            for index in range(widget.count()):
                text = widget.itemText(index)
                if not text:
                    text = str(widget.itemData(index) or f'选项 {index + 1}')
                act = QAction(text, sub)
                act.setCheckable(True)
                act.setChecked(index == widget.currentIndex())
                act.triggered.connect(
                    lambda _checked=False, c=widget, idx=index:
                    c.setCurrentIndex(idx))
                sub.addAction(act)
        else:
            act = QAction(label, menu)
            if hasattr(widget, 'icon') and not widget.icon().isNull():
                act.setIcon(widget.icon())
            act.setEnabled(widget.isEnabled())
            act.triggered.connect(
                lambda _checked=False, w=widget: w.click())
            menu.addAction(act)
    menu.exec_(QCursor.pos())
