#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
截图编辑态浮动工具条

贴在选区下沿：标注工具、颜色/线宽/字号、撤销重做清空、取色、OCR 取字、
滚动截图，以及保存/钉住/取消/复制（复制放在最后）。用真实 QPushButton 而非自绘，命中测试
与键盘可达性交给 Qt；图标由 vector_icons 程序化绘制。

只发信号，不直接碰截图流程。
"""

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (QColorDialog, QHBoxLayout, QPushButton, QWidget)

from . import vector_icons
from .capture_annotation import (
    DEFAULT_FONT_SIZE, DEFAULT_WIDTH, FONT_CHOICES, PRESET_COLORS, TOOLS,
    TOOL_LABELS, WIDTH_CHOICES)
from .toolbar_combo import SmallComboBox, chrome_width, content_width
from .toolbar_overflow import make_overflow_button, show_overflow_menu

# 工具键 → 图标名（文字标注用 T 图标，避免与「提取文本」的文档图标混淆）
_TOOL_ICONS = {
    'text': 'text_annot',
}

TOOLBAR_HEIGHT = 36
_ICON_SIZE = 20
_ICON_BUTTON_SIZE = QSize(28, 27)

# 下拉宽度按内容实测（见 toolbar_combo）：边框/内边距/箭头不再写死常量
_COLOR_SWATCH_SIZE = 14
_CUSTOM_COLOR_LABEL = '自定义…'
# 取消（退出截图）用红色叉号，与「清空标注」的垃圾桶一眼分开
_CANCEL_COLOR = '#ff6b6b'
_SWATCH_CACHE: dict = {}


def _swatch_icon(hex_color):
    """颜色下拉里的小色块（带浅色描边，深色背景上才看得出边界）"""
    cached = _SWATCH_CACHE.get(hex_color)
    if cached is not None:
        return cached
    pixmap = QPixmap(_COLOR_SWATCH_SIZE, _COLOR_SWATCH_SIZE)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QColor(255, 255, 255, 90))
    painter.setBrush(QColor(hex_color))
    painter.drawRoundedRect(
        QRectF(1.0, 1.0, _COLOR_SWATCH_SIZE - 2.0, _COLOR_SWATCH_SIZE - 2.0),
        3.0, 3.0)
    painter.end()
    icon = QIcon(pixmap)
    _SWATCH_CACHE[hex_color] = icon
    return icon

_QSS = """
QWidget#CaptureToolbar {
    background-color: rgba(35, 38, 41, 250);
    border: 1px solid #3a3d42;
    border-radius: 8px;
}
QPushButton {
    background: transparent;
    border: none;
    color: #e8e8e8;
    padding: 3px 7px;
    border-radius: 6px;
    font-size: 12px;
}
QPushButton[iconAction="true"] { padding: 2px 4px; }
QPushButton:hover { background-color: #2d2f33; }
QPushButton:pressed { background-color: #3c3f44; }
QPushButton:checked { background-color: #3b82f6; color: #ffffff; }
QPushButton#CaptureCancel:hover { background-color: #5a2a2e; }
QPushButton#CaptureCancel:pressed { background-color: #7a3238; }
QComboBox {
    background-color: #262d3b;
    border: 1px solid #3a3d42;
    border-radius: 6px;
    padding: 2px 4px;
    color: #e8e8e8;
    font-size: 12px;
    /* 全局浅色样式给 QComboBox 留了 120px 最小宽度，浮层工具条要按内容收紧 */
    min-width: 0px;
}
/* 箭头区收窄：默认/全局样式的 22px 会在小下拉里白占一大块；
   箭头本身由 SmallComboBox 自绘，QSS 这里把样式表的箭头彻底关掉 */
QComboBox::drop-down { border: none; width: 12px; }
QComboBox::down-arrow { image: none; border: none; width: 0px; height: 0px; }
QComboBox QAbstractItemView {
    background-color: #1e2430;
    border: 1px solid #333d4f;
    color: #e5eaf2;
    selection-background-color: #3b82f6;
    outline: none;
    /* 全局浅色样式留了 4px 内边距，不覆盖掉就是一圈亮色边框 */
    padding: 2px;
}
/* 字号有 13 档，弹出列表要滚动：滚动条也走工具条自己的配色 */
QComboBox QAbstractItemView QScrollBar:vertical {
    background: #1e2430;
    border: none;
    width: 8px;
    /* 不留 margin：margin 那一圈不被 QSS 背景覆盖，会露出全局浅色底 */
    margin: 0;
}
QComboBox QAbstractItemView QScrollBar::handle:vertical {
    background: #3f4a5e;
    border-radius: 3px;
    min-height: 22px;
}
QComboBox QAbstractItemView QScrollBar::handle:vertical:hover {
    background: #3b82f6;
}
QComboBox QAbstractItemView QScrollBar::add-line:vertical,
QComboBox QAbstractItemView QScrollBar::sub-line:vertical {
    height: 0px;
}
QComboBox QAbstractItemView QScrollBar::add-page:vertical,
QComboBox QAbstractItemView QScrollBar::sub-page:vertical {
    background: none;
}
"""


class CaptureToolbar(QWidget):
    """编辑态工具条：把用户意图转成信号"""

    tool_changed = pyqtSignal(str)
    color_changed = pyqtSignal(str)
    width_changed = pyqtSignal(int)
    font_size_changed = pyqtSignal(int)
    undo_clicked = pyqtSignal()
    redo_clicked = pyqtSignal()
    clear_clicked = pyqtSignal()
    eyedropper_clicked = pyqtSignal()
    ocr_clicked = pyqtSignal()
    scroll_clicked = pyqtSignal()
    copy_clicked = pyqtSignal()
    save_clicked = pyqtSignal()
    pin_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()

    def __init__(self, parent, tool='select', color=PRESET_COLORS[0],
                 width=DEFAULT_WIDTH, font_size=DEFAULT_FONT_SIZE):
        super().__init__(parent)
        self.setObjectName('CaptureToolbar')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(_QSS)
        self.setFixedHeight(TOOLBAR_HEIGHT)
        self.setFocusPolicy(Qt.NoFocus)

        self._tool_buttons = {}
        self._trimmable = []
        self._current_color = color

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(2)

        # 1) 工具组
        for key in TOOLS:
            button = self._icon_button(
                _TOOL_ICONS.get(key, key), TOOL_LABELS[key], checkable=True)
            button.clicked.connect(
                lambda _checked=False, k=key: self.tool_changed.emit(k))
            self._tool_buttons[key] = button
            layout.addWidget(button)
        layout.addSpacing(5)

        # 2) 属性组：颜色下拉 + 吸管
        self.eyedropper_button = self._icon_button(
            'eyedropper', '吸取屏幕颜色', checkable=True)
        self.eyedropper_button.clicked.connect(
            lambda _checked=False: self.eyedropper_clicked.emit())
        layout.addWidget(self.eyedropper_button)

        self.color_combo = self._color_combo()
        layout.addWidget(self.color_combo)
        layout.addSpacing(5)

        self.width_combo = self._combo(
            [f'{w} px' for w in WIDTH_CHOICES], WIDTH_CHOICES, width,
            '线宽', self.width_changed)
        self.font_combo = self._combo(
            [f'{s} px' for s in FONT_CHOICES], FONT_CHOICES, font_size,
            '字号', self.font_size_changed)
        # 两个下拉收起后显示的都是「4 px」「18 px」，取同一宽度（最宽的那个决定）
        # 看上去才是齐的；宽度按内容实测，刚好放得下，不多留空
        combo_width = max(content_width(self.width_combo) + chrome_width(self.width_combo),
                          content_width(self.font_combo) + chrome_width(self.font_combo))
        for combo in (self.width_combo, self.font_combo):
            combo.set_fit_width(combo_width)
            layout.addWidget(combo)
        layout.addSpacing(5)

        # 3) 编辑操作
        self.undo_button = self._icon_button('undo', '撤销 (Ctrl+Z)')
        self.undo_button.clicked.connect(self.undo_clicked.emit)
        layout.addWidget(self.undo_button)
        self.redo_button = self._icon_button('redo', '重做 (Ctrl+Y)')
        self.redo_button.clicked.connect(self.redo_clicked.emit)
        layout.addWidget(self.redo_button)
        self.clear_button = self._icon_button('trash', '清空全部标注')
        self.clear_button.clicked.connect(self.clear_clicked.emit)
        layout.addWidget(self.clear_button)
        layout.addSpacing(5)

        # 4) 专项功能
        self.ocr_button = self._icon_button('ocr', '提取图中文字（本地 OCR）')
        self.ocr_button.clicked.connect(self.ocr_clicked.emit)
        layout.addWidget(self.ocr_button)
        # 长截图仍是实验特性：需要用户自己滚动页面，动态内容（视频/动画/吸顶栏）
        # 可能拼接错位。按钮上直接写明，免得用户按"稳定功能"的预期去用它。
        self.scroll_button = self._icon_button(
            'scroll', '长截图（实验特性 · 需自己滚动页面）')
        self.scroll_button.clicked.connect(self.scroll_clicked.emit)
        layout.addWidget(self.scroll_button)
        layout.addSpacing(5)

        # 5) 输出动作：最后一个按钮固定为「复制到剪贴板」，
        #    用户顺着从左到右扫过去，最右端就是最常用的收尾动作。
        self.save_button = self._icon_button('save', '保存 (Ctrl+S)')
        self.save_button.clicked.connect(self.save_clicked.emit)
        layout.addWidget(self.save_button)
        self.pin_button = self._icon_button('pin', '钉到屏幕 (P)')
        self.pin_button.clicked.connect(self.pin_clicked.emit)
        layout.addWidget(self.pin_button)
        self.cancel_button = self._icon_button(
            'close', '取消 (ESC)', color=_CANCEL_COLOR)
        self.cancel_button.setObjectName('CaptureCancel')
        self.cancel_button.clicked.connect(self.cancel_clicked.emit)
        layout.addWidget(self.cancel_button)
        self.copy_button = self._icon_button('copy', '复制到剪贴板 (Ctrl+C)')
        self.copy_button.clicked.connect(self.copy_clicked.emit)
        layout.addWidget(self.copy_button)

        # 宽度不够时按「先省低频专项、再省次要属性、后省常用图形工具」折叠；
        # 所有被折叠的项仍可通过「»」溢出菜单访问，不会彻底失联
        self._trimmable = [
            self.scroll_button,
            self.ocr_button,
            self._tool_buttons['eraser'],
            self._tool_buttons['mosaic'],
            self._tool_buttons['step'],
            self.eyedropper_button,
            self.redo_button,
            self._tool_buttons['highlight'],
            self._tool_buttons['pen'],
            self.font_combo,
            self.width_combo,
            self.color_combo,
            self._tool_buttons['text'],
            self._tool_buttons['ellipse'],
            self._tool_buttons['line'],
            self._tool_buttons['arrow'],
        ]
        self._trim_labels = {
            self.color_combo: '标注颜色',
            self.width_combo: '线宽',
            self.font_combo: '字号',
        }
        self.overflow_button = make_overflow_button(self, self._show_more_menu)
        layout.insertWidget(layout.indexOf(self.cancel_button),
                            self.overflow_button)

        self.set_tool(tool)
        self.set_color(color)
        self.set_undo_state(False, False)

    def _show_more_menu(self):
        show_overflow_menu(self, self._trimmable, self._trim_labels)

    # ---- 构造辅助 ----

    def _icon_button(self, icon_name, tooltip, checkable=False, color=None):
        button = QPushButton(self)
        button.setIcon(vector_icons.icon(icon_name) if color is None
                       else vector_icons.icon(icon_name, color))
        button.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))
        button.setFixedSize(_ICON_BUTTON_SIZE)
        button.setCheckable(checkable)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setProperty('iconAction', True)
        return button

    def _combo(self, labels, values, current, tooltip, signal):
        combo = SmallComboBox(self)
        combo.setFocusPolicy(Qt.NoFocus)
        combo.setToolTip(tooltip)
        for label, value in zip(labels, values):
            combo.addItem(label, value)
        index = combo.findData(current)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(
            lambda _i, c=combo, s=signal: s.emit(c.currentData()))
        return combo

    def _color_combo(self):
        """颜色下拉：8 个预设色块 + 自定义颜色（QColorDialog）"""
        combo = SmallComboBox(self)
        combo.setFocusPolicy(Qt.NoFocus)
        combo.setCursor(Qt.PointingHandCursor)
        combo.setIconSize(QSize(_COLOR_SWATCH_SIZE, _COLOR_SWATCH_SIZE))
        for hex_color in PRESET_COLORS:
            combo.addItem(_swatch_icon(hex_color), '', hex_color)
            combo.setItemData(combo.count() - 1, hex_color, Qt.ToolTipRole)
        combo.addItem(_CUSTOM_COLOR_LABEL)
        # 收起时只显示一个色块：宽度 = 色块 + 边框/内边距/箭头，
        # 不按「自定义…」的文本宽度撑开；弹出列表单独放宽到放得下文字
        combo.fit_content(_COLOR_SWATCH_SIZE)
        combo.view().setMinimumWidth(content_width(combo) + chrome_width(combo))
        # activated 只在用户交互时发，程序里 set_color 不会弹出对话框
        combo.activated.connect(self._on_color_activated)
        return combo

    def _on_color_activated(self, index):
        """选中预设色直接生效；「自定义…」弹取色对话框"""
        data = self.color_combo.itemData(index)
        if data:
            self.color_changed.emit(data)
            return
        previous = self._current_color
        picked = QColorDialog.getColor(QColor(previous), self, '选择标注颜色')
        if picked.isValid():
            self.color_changed.emit(picked.name())
        else:
            # 取消：退回原来选中的颜色，别停在「自定义…」上
            self.set_color(previous)

    # ---- 状态同步 ----

    def set_tool(self, key):
        """同步工具按钮选中态（不触发信号）"""
        if key not in self._tool_buttons:
            return
        for name, button in self._tool_buttons.items():
            button.setChecked(name == key)
        # 吸管只在「取色中」保持按下
        if key != 'eyedropper':
            self.eyedropper_button.setChecked(False)

    def set_eyedropper(self, active):
        """取色模式开关的视觉反馈"""
        self.eyedropper_button.setChecked(bool(active))

    def set_color(self, hex_color):
        """同步颜色下拉；自定义色会作为新条目插到「自定义…」之前"""
        self._current_color = hex_color
        if self.color_combo is None:
            return
        combo = self.color_combo
        index = combo.findData(hex_color)
        combo.blockSignals(True)
        if index < 0:
            index = max(0, combo.count() - 1)
            combo.insertItem(index, _swatch_icon(hex_color), '', hex_color)
            combo.setItemData(index, hex_color, Qt.ToolTipRole)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)
        combo.setToolTip(f'标注颜色 {hex_color}')

    def set_width(self, width):
        """外部（滚轮/选中图元）改了线宽：只同步选中项，不回头发信号"""
        self._select_combo_value(self.width_combo, width)

    def set_font_size(self, size):
        """外部（滚轮/选中图元）改了字号：只同步选中项，不回头发信号"""
        self._select_combo_value(self.font_combo, size)

    @staticmethod
    def _select_combo_value(combo, value):
        index = combo.findData(value)
        if index < 0:
            return
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def set_undo_state(self, can_undo, can_redo):
        self.undo_button.setEnabled(bool(can_undo))
        self.redo_button.setEnabled(bool(can_redo))

    def set_busy(self, busy):
        """OCR / 滚动截图进行中：禁用会重复发起的按钮"""
        for button in (self.ocr_button, self.scroll_button, self.copy_button,
                       self.save_button, self.pin_button):
            button.setEnabled(not busy)

    # ---- 布局 ----

    def fit_width(self, max_width):
        """每次按当前可用宽度重算，保证宽选区里被藏掉的按钮能回来"""
        self.overflow_button.setVisible(False)
        for widget in self._trimmable:
            widget.setVisible(True)
        if self.sizeHint().width() > max_width:
            self.overflow_button.setVisible(True)
            for widget in self._trimmable:
                if self.sizeHint().width() <= max_width:
                    break
                widget.setVisible(False)
        return self.sizeHint().width()

    def preferred_width(self):
        return self.sizeHint().width()
