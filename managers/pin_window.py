#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
结果钉屏浮窗

把"含译文覆盖"的结果图钉在屏幕上：置顶、无边框、可拖动、
拖边/拖角缩放、滚轮缩放、悬浮关闭按钮，双击或 ESC 关闭。
有道截图翻译的"钉住"即此行为。
"""

from PyQt5.QtCore import QPoint, QRect, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QKeySequence, QPainter, QPen
from PyQt5.QtWidgets import QMenu, QWidget

from . import clipboard

import logging

logger = logging.getLogger('screenshot-translation')

# 钉住的窗口没有 Qt 父级，需要模块级引用防止被 Python GC 回收
_pins: set = set()

MIN_SCALE = 0.4
MAX_SCALE = 4.0

# 鼠标离窗口边缘多近算「贴着边线」（逻辑像素）
_EDGE_HIT = 6

# 光标方向 → Qt 光标形状
_DIR_CURSORS = {
    'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor,
    't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor,
    'lt': Qt.SizeFDiagCursor, 'rb': Qt.SizeFDiagCursor,
    'rt': Qt.SizeBDiagCursor, 'lb': Qt.SizeBDiagCursor,
}


class PinWindow(QWidget):
    """钉屏结果图窗口"""

    def __init__(self, pixmap, top_left=None, title='钉住的翻译结果',
                 config_manager=None):
        """
        Args:
            pixmap (QPixmap): 要显示的结果图（原始像素尺寸）
            top_left (QPoint 或 None): 初始屏幕位置，None 时居中显示
            title (str): 窗口标题（纯截图模式下为「钉住的截图」）
            config_manager: 读取 [Capture] 段的保存参数，可为 None
        """
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_DeleteOnClose)
        # QWidget 默认 NoFocus：没有焦点策略的话 ESC / Ctrl+C / Ctrl+S 的
        # keyPressEvent 根本收不到真实按键，必须先声明可聚焦。
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle(title)

        self._source = pixmap
        self._config_manager = config_manager
        self._scale = 1.0
        self._drag_offset = None
        self._resize_dir = ''
        self._resize_start = None
        # 鼠标是否贴着窗口边线：贴着时描边加粗提亮，提示这条边可以抓
        self._edge_hover = False
        self._hover_inside = False
        self._close_hover = False

        _pins.add(self)

        # 不开鼠标跟踪的话，鼠标在窗口内移动不产生 mouseMoveEvent，
        # 边线悬浮就永远触发不了
        self.setMouseTracking(True)

        # QPixmap.width() 给的是物理像素，窗口的 resize/move 用的是逻辑坐标：
        # 不除 devicePixelRatio 的话高分屏上钉出来的图会比原选区大 (倍率-1) 倍
        dpr = self._source.devicePixelRatio() or 1.0
        self._base_size = QSize(max(1, round(self._source.width() / dpr)),
                                max(1, round(self._source.height() / dpr)))
        self.resize(self._base_size)
        if top_left is not None:
            self.move(top_left)
        else:
            self._center_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def closeEvent(self, event):
        """关闭时释放模块级引用，避免钉住的图一直占内存"""
        _pins.discard(self)
        super().closeEvent(event)

    def _center_on_screen(self):
        """没有指定位置时放在主屏中央"""
        from PyQt5.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.availableGeometry()
        self.move(geometry.center().x() - self.width() // 2,
                  geometry.center().y() - self.height() // 2)

    def _close_rect(self):
        """右上角悬浮关闭按钮的命中区域（逻辑坐标）"""
        return QRect(max(0, self.width() - 28), 4, 24, 24)

    def paintEvent(self, event):
        """绘制结果图、边线描边，以及鼠标进入窗口时的右上角关闭按钮"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(self.rect(), self._source)
        if self._edge_hover:
            glow = QColor(96, 165, 250, 110)
            painter.setPen(QPen(glow, 6))
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
            painter.setPen(QPen(QColor('#93c5fd'), 3))
        else:
            painter.setPen(QPen(QColor('#3b82f6'), 2))
        painter.drawRect(self.rect().adjusted(1, 1, -1, -1))

        if self._hover_inside or self._close_hover:
            from PyQt5.QtGui import QBrush
            btn = self._close_rect()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(220, 38, 38, 235)
                                    if self._close_hover
                                    else QColor(15, 23, 42, 185)))
            painter.drawEllipse(btn)
            painter.setPen(QPen(QColor('#ffffff'), 2))
            font = QFont(painter.font())
            font.setPixelSize(15)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(btn, Qt.AlignCenter, '×')
        painter.end()

    def _hit_resize_dir(self, pos):
        """判断坐标落在哪条边/哪个角上，返回含 l/r/t/b 的方向串"""
        rect = self.rect()
        left = pos.x() <= _EDGE_HIT
        right = pos.x() >= rect.width() - 1 - _EDGE_HIT
        top = pos.y() <= _EDGE_HIT
        bottom = pos.y() >= rect.height() - 1 - _EDGE_HIT
        return (('l' if left else 'r' if right else '')
                + ('t' if top else 'b' if bottom else ''))

    def _update_cursor(self, pos):
        """按鼠标所在边/角切换缩放光标方向"""
        direction = self._hit_resize_dir(pos)
        if direction in _DIR_CURSORS:
            self.setCursor(_DIR_CURSORS[direction])
        else:
            self.unsetCursor()

    def _update_edge_hover(self, pos):
        """鼠标是否落在窗口边缘那一圈；状态变化才重绘"""
        rect = self.rect()
        near = (pos.x() <= _EDGE_HIT or pos.x() >= rect.width() - 1 - _EDGE_HIT
                or pos.y() <= _EDGE_HIT
                or pos.y() >= rect.height() - 1 - _EDGE_HIT)
        close_near = self._close_rect().contains(pos)
        if near != self._edge_hover or close_near != self._close_hover:
            self._edge_hover = near
            self._close_hover = close_near
            self.update()

    def enterEvent(self, event):
        self._hover_inside = True
        self.update()
        super().enterEvent(event)

    def mousePressEvent(self, event):
        """左键：点在关闭钮上关闭；点在边/角上缩放；其余位置拖动"""
        if event.button() == Qt.LeftButton:
            pos = event.pos()
            if self._close_rect().contains(pos):
                self.close()
                event.accept()
                return
            direction = self._hit_resize_dir(pos)
            if direction:
                self._resize_dir = direction
                self._resize_start = (event.globalPos(), QRect(self.geometry()))
                self.setCursor(_DIR_CURSORS.get(direction, Qt.SizeHorCursor))
            else:
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        """拖拽缩放 / 平移窗口；未按下时更新边线、关闭钮与光标反馈"""
        if self._resize_dir and self._resize_start is not None \
                and event.buttons() & Qt.LeftButton:
            start_pos, start_geo = self._resize_start
            delta = event.globalPos() - start_pos
            self._apply_resize(delta)
            event.accept()
            return
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        self._hover_inside = True
        self._update_edge_hover(event.pos())
        self._update_cursor(event.pos())

    def _apply_resize(self, delta):
        """按方向串把全局位移换算成新窗口矩形，保持对边/对角不动"""
        if self._resize_start is None:
            return
        _start_pos, start = self._resize_start
        direction = self._resize_dir
        min_w = max(40, round(self._base_size.width() * MIN_SCALE))
        min_h = max(40, round(self._base_size.height() * MIN_SCALE))
        max_w = round(self._base_size.width() * MAX_SCALE)
        max_h = round(self._base_size.height() * MAX_SCALE)
        left, top = start.left(), start.top()
        right, bottom = start.right() + 1, start.bottom() + 1
        if 'l' in direction:
            left = max(right - max_w, min(left + delta.x(), right - min_w))
        elif 'r' in direction:
            right = min(left + max_w, max(right + delta.x(), left + min_w))
        if 't' in direction:
            top = max(bottom - max_h, min(top + delta.y(), bottom - min_h))
        elif 'b' in direction:
            bottom = min(top + max_h, max(bottom + delta.y(), top + min_h))
        new_w, new_h = max(min_w, right - left), max(min_h, bottom - top)
        self.setGeometry(QRect(QPoint(left, top), QSize(new_w, new_h)))
        # 同步缩放基准，后续滚轮缩放以当前比例为基准继续放大缩小
        self._scale = max(MIN_SCALE, min(
            MAX_SCALE, ((new_w / max(1, self._base_size.width()))
                        + (new_h / max(1, self._base_size.height()))) / 2.0))

    def leaveEvent(self, event):
        """鼠标移出窗口：边线、关闭钮高亮都收掉"""
        self._hover_inside = False
        if self._edge_hover or self._close_hover:
            self._edge_hover = False
            self._close_hover = False
            self.update()
        if not self._resize_dir and self._drag_offset is None:
            self.unsetCursor()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        """结束拖动或缩放"""
        self._drag_offset = None
        self._resize_dir = ''
        self._resize_start = None
        self._update_cursor(event.pos())

    def mouseDoubleClickEvent(self, event):
        """双击关闭（点在右上角关闭钮上同样关闭）"""
        self.close()

    def wheelEvent(self, event):
        """滚轮缩放，围绕视口中心放缩并同步窗口大小（保持当前宽高比）"""
        factor = 1.15 if event.delta() > 0 else 1 / 1.15
        target = max(MIN_SCALE, min(MAX_SCALE, self._scale * factor))
        ratio = target / self._scale if self._scale > 0 else factor
        min_w, min_h = max(40, round(self._base_size.width() * MIN_SCALE)), \
            max(40, round(self._base_size.height() * MIN_SCALE))
        max_w, max_h = round(self._base_size.width() * MAX_SCALE), \
            round(self._base_size.height() * MAX_SCALE)
        new_w = max(min_w, min(max_w, round(self.width() * ratio)))
        new_h = max(min_h, min(max_h, round(self.height() * ratio)))
        if new_w == self.width() and new_h == self.height():
            return
        self._scale = target
        center = self.mapToGlobal(self.rect().center())
        self.resize(new_w, new_h)
        self.move(center - self.rect().center())
        # 窗口尺寸变了，鼠标相对边缘的位置也跟着变：按当前光标重新判定一次，
        # 否则缩放后边线会停在放大前的状态
        self._update_edge_hover(self.mapFromGlobal(QCursor.pos()))

    def keyPressEvent(self, event):
        """ESC 关闭，Ctrl+C 复制，Ctrl+S 保存"""
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.matches(QKeySequence.Copy):
            # 注意用 QKeySequence.Copy：QKeyEvent 上没有 Copy 属性，
            # 写 event.Copy 会在任意按键时抛 AttributeError
            self._copy()
        elif event.matches(QKeySequence.Save):
            self._save()
        else:
            super().keyPressEvent(event)

    def _copy(self):
        """复制原图到剪贴板（非阻塞，带生效校验）"""
        def copied(ok):
            if ok:
                logger.info("已复制钉住的图片到剪贴板")
        clipboard.set_pixmap_later(self._source, on_done=copied)

    def _save(self, quick=None):
        """按 [Capture] 配置把钉住的图存盘；Ctrl+S 尊重 quick_save，菜单项强制另存对话框"""
        from . import capture_output
        cfg = self._config_manager

        def option(name, fallback):
            try:
                return cfg.get_capture_option(name, fallback=fallback) if cfg \
                    else fallback
            except Exception:
                return fallback

        def int_option(name, default, lo, hi):
            try:
                return max(lo, min(hi, int(str(option(name, default)).strip())))
            except Exception:
                return default

        if quick is None:
            quick = str(option('quick_save', 'false')).strip().lower() in (
                '1', 'true', 'yes', 'on')
        capture_output.save_pixmap(
            self._source,
            fmt=option('format', 'png'),
            quality=int_option('jpg_quality', 90, 1, 100),
            directory=option('save_dir', '') or None,
            template=option('filename_template', ''),
            quick=bool(quick), parent=self, title='保存钉住的截图')

    def contextMenuEvent(self, event):
        """右键菜单：复制 / 快速保存 / 保存到文件 / 置顶 / 透明度 / 关闭"""
        menu = QMenu(self)
        menu.addAction('复制图片', self._copy)
        menu.addAction('快速保存到默认目录', lambda: self._save(quick=True))
        menu.addAction('保存到文件…', lambda: self._save(quick=False))
        menu.addSeparator()

        top_action = menu.addAction('置顶')
        top_action.setCheckable(True)
        top_action.setChecked(
            bool(self.windowFlags() & Qt.WindowStaysOnTopHint))
        top_action.triggered.connect(self._toggle_top)

        opacity_menu = menu.addMenu('透明度')
        for value in (100, 85, 70, 50):
            action = opacity_menu.addAction(f'{value}%')
            action.triggered.connect(
                lambda _checked=False, v=value: self.setWindowOpacity(v / 100))

        menu.addSeparator()
        menu.addAction('关闭', self.close)
        menu.exec_(event.globalPos())

    def _toggle_top(self, checked):
        """切换置顶：改 windowFlags 会隐藏窗口，必须重新 show"""
        was_visible = self.isVisible()
        flags = self.windowFlags()
        if checked:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            # setWindowFlags 会重建原生窗口并丢掉焦点：不重新抢回来的话
            # ESC / Ctrl+C / Ctrl+S 又收不到按键，直到用户点一下窗口
            self.raise_()
            self.activateWindow()
            self.setFocus()
