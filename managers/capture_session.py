#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
仅截图编辑态编排（CaptureSessionMixin）

从 managers/screenshot.py 拆出来的一组方法：框选确认后的编辑态（标注 / 取字 /
滚动截图 / 输出）以及它的忙碌态、提示条、长截图横幅与结果回投。

为什么拆：
- 这些方法只服务"仅截图"这一条路径，与"识别 + 翻译 + 就地覆盖"主流程互不相干；
  混在一个近 4000 行的类里，改长截图就得在整份文件里做上下文切换。
- 拆成 mixin 后行为完全不变：方法仍然挂在 ScreenshotWidget 上，属性、信号、
  其它方法（_show_toolbar / _copy_image / _save_image / _pin_result /
  _cancel_screenshot / capture_option*）都还在原类里。

关于剪贴板：这里不直接 import clipboard，而是每次调用时从 managers.screenshot
上取——测试用"替换 screenshot 模块属性"的方式拦截剪贴板写入，mixin 跟着主模块
取值才能被同样的方式拦住。
"""

import logging

from PyQt5.QtCore import Qt, QRect, QPoint, QSize, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QApplication

from . import capture_output, result_render
from .capture_annotation import (DEFAULT_FONT_SIZE, DEFAULT_WIDTH, FONT_CHOICES,
                                 PRESET_COLORS, WIDTH_CHOICES)
from .capture_editor import CaptureEditor
from .capture_toolbar import CaptureToolbar
from .scroll_banner import ScrollCaptureBanner

logger = logging.getLogger('screenshot-translation')


def _clipboard():
    """取剪贴板模块（跟随 managers.screenshot 上的同名属性，便于测试拦截）"""
    from . import screenshot
    return screenshot.clipboard


class CaptureSessionMixin:
    """仅截图编辑态：标注工具条、取字、滚动截图、输出与忙碌态兜底"""

    # ---- 编辑态进入与工具条 ----

    def _enter_capture_edit(self):
        """框选确认后进入编辑态：标注 / 取字 / 滚动截图 / 输出"""
        if self._capture_editor is None:
            editor = CaptureEditor(self)
            editor.set_color(self.capture_option('pen_color', PRESET_COLORS[0]))
            editor.set_width(self.capture_option_int(
                'pen_width', DEFAULT_WIDTH,
                WIDTH_CHOICES[0], WIDTH_CHOICES[-1]))
            editor.set_font_size(self.capture_option_int(
                'font_size', DEFAULT_FONT_SIZE,
                FONT_CHOICES[0], FONT_CHOICES[-1]))
            editor.on_state_changed = self._on_capture_state_changed
            # 滚轮/选中图元改了线宽字号时同步工具条下拉
            editor.on_style_changed = self._on_capture_style_changed
            self._capture_editor = editor
        else:
            # 重新取景：旧标注属于旧画面，全部丢弃
            had_shapes = bool(self._capture_editor.shapes)
            self._capture_editor.reset_for_new_selection()
            if had_shapes:
                self._show_capture_toast('选区已重新取景，原标注已清空')
        self._capture_edit = True
        self._window_hover_rect = None
        self._ensure_capture_toolbar()
        self._show_toolbar()
        self.update()

    def _ensure_capture_toolbar(self):
        """创建编辑态工具条（复用同一实例，保留工具/颜色选择）"""
        editor = self._capture_editor
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_busy(False)
            return
        toolbar = CaptureToolbar(
            self, tool=editor.tool, color=editor.color,
            width=editor.width, font_size=editor.font_size)
        toolbar.tool_changed.connect(self._capture_set_tool)
        toolbar.color_changed.connect(self._capture_set_color)
        toolbar.width_changed.connect(self._capture_set_width)
        toolbar.font_size_changed.connect(self._capture_set_font_size)
        toolbar.undo_clicked.connect(editor.undo)
        toolbar.redo_clicked.connect(editor.redo)
        toolbar.clear_clicked.connect(editor.clear)
        toolbar.eyedropper_clicked.connect(self._capture_toggle_eyedropper)
        toolbar.ocr_clicked.connect(self._capture_ocr)
        toolbar.scroll_clicked.connect(self._capture_scroll)
        toolbar.copy_clicked.connect(lambda: self._copy_image('original'))
        toolbar.save_clicked.connect(lambda: self._save_image('original'))
        toolbar.pin_clicked.connect(self._pin_result)
        toolbar.cancel_clicked.connect(self._cancel_screenshot)
        self._capture_toolbar = toolbar
        self._on_capture_state_changed(
            bool(editor.undo_stack), bool(editor.redo_stack))

    def _on_capture_state_changed(self, can_undo, can_redo):
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_undo_state(can_undo, can_redo)
            if self._capture_editor is not None:
                # 吸管取色完成或 Esc 退出时，同步工具条吸管按钮选中态与当前色
                editor = self._capture_editor
                self._capture_toolbar.set_eyedropper(editor.eyedropper_mode)
                self._capture_toolbar.set_color(editor.color)

    def _on_capture_style_changed(self, kind, value):
        """线宽/字号/取色变化：同步工具条下拉的选中项，并安排一次偏好落盘"""
        toolbar = self._capture_toolbar
        if toolbar is not None:
            if kind == 'width':
                toolbar.set_width(value)
            elif kind == 'color':
                toolbar.set_color(value)
            else:
                toolbar.set_font_size(value)
        self._schedule_persist_pref()

    # ---- 偏好落盘 ----

    def _schedule_persist_pref(self):
        """滚轮连调时攒一下再写 ini，避免每拨一格都落一次盘"""
        if self._pref_timer is None:
            self._pref_timer = QTimer(self)
            self._pref_timer.setSingleShot(True)
            self._pref_timer.timeout.connect(self._persist_capture_pref)
        self._pref_timer.start(500)

    def _persist_capture_pref(self):
        """把当前颜色/线宽/字号写回 [Capture]，下次截图保持一致"""
        if self.config_manager is None or self._capture_editor is None:
            return
        editor = self._capture_editor
        try:
            with self.config_manager.batch():
                self.config_manager.set_capture_option('pen_color', editor.color)
                self.config_manager.set_capture_option('pen_width', str(editor.width))
                self.config_manager.set_capture_option('font_size', str(editor.font_size))
        except Exception:
            logger.debug("保存截图偏好失败，忽略")

    # ---- 工具条动作 ----

    def _capture_set_tool(self, key):
        if self._capture_editor is not None:
            self._capture_editor.set_tool(key)
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_tool(key)
            self._capture_toolbar.set_eyedropper(False)
        self.setCursor(QCursor(
            Qt.ArrowCursor if key == 'select' else Qt.CrossCursor))
        self.update()

    def _capture_set_color(self, hex_color):
        if self._capture_editor is not None:
            self._capture_editor.set_color(hex_color)
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_color(hex_color)
        self._persist_capture_pref()
        self.update()

    def _capture_set_width(self, width):
        if self._capture_editor is not None:
            self._capture_editor.set_width(width)
        self._persist_capture_pref()
        self.update()

    def _capture_set_font_size(self, size):
        if self._capture_editor is not None:
            self._capture_editor.set_font_size(size)
        self._persist_capture_pref()
        self.update()

    def _capture_toggle_eyedropper(self):
        editor = self._capture_editor
        if editor is None:
            return
        editor.set_eyedropper(not editor.eyedropper_mode)
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_eyedropper(editor.eyedropper_mode)
        self.setCursor(QCursor(
            Qt.CrossCursor if editor.eyedropper_mode else Qt.ArrowCursor))

    def _capture_ocr(self):
        """工具条「取字」：本地 OCR，不联网"""
        if self._capture_busy:
            return
        image = (self._result or {}).get('image')
        if image is None:
            return
        self.set_capture_busy(True)
        self.ocr_requested.emit(image)

    def _capture_scroll(self):
        """工具条「滚动截图」：让开遮罩，由用户自己滚动，后台定时抓帧拼接"""
        if self._capture_busy:
            return
        image = (self._result or {}).get('image')
        rect = self._result_rect
        if image is None or rect is None:
            return
        from .capture_scroll import MAX_DURATION_SECONDS
        # 相对整屏抓拍图的物理像素开区间裁剪框：与 _confirm_selection 同一映射
        # （混合 DPI 校准时含局部原点物理偏移与横纵各自倍率）
        to_box = getattr(self, 'local_rect_to_image_box', None)
        if callable(to_box):
            crop_box = to_box(rect)
        else:
            scale_x = self._grab_scale or 1.0
            scale_y = self._grab_scale_y or 1.0
            crop_box = (
                max(0, int(rect.left() * scale_x)),
                max(0, int(rect.top() * scale_y)),
                int((rect.left() + rect.width()) * scale_x),
                int((rect.top() + rect.height()) * scale_y))
        context = {
            'crop_box': crop_box,
            'all_screens': bool(self._cover_all_screens),
        }
        # 当次会话由用户决定何时结束，兜底时限得放到抓帧线程的上限之外
        self.set_capture_busy(
            True, timeout_ms=int(MAX_DURATION_SECONDS * 1000) + 15000)
        # 遮罩是置顶全屏窗口，不藏起来就会盖住要滚动的页面，
        # 抓帧也正好需要干净的桌面
        self.hide()
        self.scroll_requested.emit(context, image)

    # ---- 长截图横幅 ----

    def show_scroll_banner(self, finish_event, cancel_event, progress):
        """显示长截图控制面板；放在选区之外，避免被长图的裁剪框收进去"""
        self.hide_scroll_banner()
        banner = ScrollCaptureBanner(finish_event, cancel_event, progress)
        size = banner.sizeHint()
        width, height = size.width(), size.height()
        origin = self._desktop_rect.topLeft()
        selection = QRect(self._result_rect or self.rect()).translated(origin)
        # 放在选区所在显示器的可用区域（副屏选区横幅落在副屏而不是主屏）；
        # 四个角都与选区相交时不显示横幅，避免污染抓帧内容，靠热键结束
        screen = (QApplication.screenAt(selection.center())
                  or QApplication.primaryScreen())
        area = (screen.availableGeometry() if screen is not None
                else QRect(0, 0, self.screen_width, self.screen_height))
        candidates = (
            QPoint(area.right() - width - 12, area.top() + 12),
            QPoint(area.left() + 12, area.top() + 12),
            QPoint(area.right() - width - 12, area.bottom() - height - 12),
            QPoint(area.left() + 12, area.bottom() - height - 12),
        )
        for pos in candidates:
            if not QRect(pos, QSize(width, height)).intersects(selection):
                banner.move(pos)
                banner.show()
                self._scroll_banner = banner
                return
        # 选区几乎占满屏幕：没有不污染抓帧的位置，退化为截图快捷键结束
        banner.stop()
        banner.deleteLater()
        logger.info("选区过大，不显示长截图控制面板，请用截图快捷键结束")

    def hide_scroll_banner(self):
        """收起长截图控制面板（结果回投、遮罩关闭时都要调）"""
        banner = self._scroll_banner
        self._scroll_banner = None
        if banner is not None:
            banner.stop()
            banner.hide()
            banner.deleteLater()

    # ---- 忙碌态与兜底 ----

    def _restore_if_capture_stuck(self):
        """结果迟迟没回投：恢复遮罩显示与编辑态，避免永久隐藏/忙碌"""
        if not self._capture_busy:
            return
        logger.warning("截图后台任务结果未回投，超时复位编辑态")
        if not self.isVisible():
            self.show()
            self.raise_()
            self.activateWindow()
            self.setFocus()
        self.hide_scroll_banner()
        self.set_capture_busy(False)
        self._show_capture_toast('处理超时，请重试')

    def set_capture_busy(self, busy, timeout_ms=30000):
        """
        OCR / 长截图进行中：禁用重复发起，并显示忙碌提示

        Args:
            busy (bool): 是否进入忙碌态
            timeout_ms (int): 结果迟迟不回投时的兜底复位时限
        """
        self._capture_busy = bool(busy)
        if self._capture_toolbar is not None:
            self._capture_toolbar.set_busy(busy)
        self._capture_toast = '处理中…' if busy else ''
        if busy:
            if self._capture_watchdog is None:
                # 子 QTimer 随窗口一起销毁，不会在窗口已关闭后回调到废对象
                self._capture_watchdog = QTimer(self)
                self._capture_watchdog.setSingleShot(True)
                self._capture_watchdog.timeout.connect(
                    self._restore_if_capture_stuck)
            self._capture_watchdog.start(int(timeout_ms))
        elif self._capture_watchdog is not None:
            self._capture_watchdog.stop()
        self.update()

    # ---- 结果回投 ----

    def on_ocr_finished(self, text):
        """OCR 结果回投（主线程）：弹可编辑结果窗"""
        self.set_capture_busy(False)
        if not text:
            self._show_capture_toast('未识别到文字')
            return
        try:
            from . import capture_ocr
            capture_ocr.show_result(self, text)
        except Exception:
            logger.exception("展示 OCR 结果失败")
        self._show_capture_toast(f'已提取 {len(text)} 个字符')

    def _restore_after_scroll(self):
        """长截图期间遮罩是隐藏的：取消/失败时把编辑态完整恢复回来"""
        self.show()
        self.raise_()
        # 隐藏期间键盘焦点已经丢了，不重新抢回来的话 ESC / Ctrl+S 全部失灵
        self.activateWindow()
        self.setFocus()

    def on_scroll_finished(self, image, canceled=False):
        """长截图结果回投（主线程）：成功后直接展示长图，而不是回到截图页面

        取消或没拼出图时仍恢复原编辑态，方便重新选区或重试；成功时把长图
        交给独立预览窗（可滚动/缩放/复制/保存），遮罩随即收起并释放。
        """
        truncated = bool(getattr(self, '_scroll_truncated', False))
        self._scroll_truncated = False
        self.hide_scroll_banner()
        self.set_capture_busy(False)
        if canceled or image is None or image.width <= 0 or image.height <= 0:
            self._restore_after_scroll()
            if canceled:
                toast = '已取消长截图'
            elif truncated:
                toast = '长截图已达上限或中断，未生成有效长图'
            else:
                toast = '长截图未完成'
            self._show_capture_toast(toast, duration_ms=3200 if truncated else 1800)
            return
        pixmap = result_render.pil_to_qpixmap(image)
        if pixmap is None:
            self._restore_after_scroll()
            self._show_capture_toast('长图生成失败')
            return
        _clipboard().set_pixmap_later(pixmap, on_done=None)
        if self.capture_option_bool('quick_save'):
            # 只写盘、不跑「保存后动作」：遮罩马上要关，那里面排的关闭回调
            # 会打在一个已经销毁的窗口上。保存入口仍在结果窗的「保存…」按钮。
            try:
                capture_output.save_pixmap(
                    pixmap,
                    fmt=self.capture_option('format', 'png'),
                    quality=self.capture_option_int('jpg_quality', 90, 1, 100),
                    directory=self.capture_option('save_dir', '') or None,
                    template=self.capture_option('filename_template', ''),
                    quick=True, parent=None, title='保存长截图')
            except Exception:
                logger.exception('长截图快速保存失败')

        try:
            from .scroll_result import show_scroll_result
            window = show_scroll_result(pixmap, config_manager=self.config_manager)
        except Exception:
            logger.exception('展示长截图结果窗失败，退回截图编辑态')
            self._restore_after_scroll()
            self._show_capture_toast('长图预览打开失败，长图已复制到剪贴板')
            return
        if window is None:
            self._restore_after_scroll()
            self._show_capture_toast('长图生成失败')
            return
        if truncated and hasattr(window, 'set_notice'):
            window.set_notice(
                f'注意：本次长截图因达到高度/段数上限或抓帧中断提前结束，'
                f'当前 {image.width}×{image.height} 可能未包含全部滚动内容')
        # 结果窗是独立窗口，不随遮罩关闭。这里借 screenshot_canceled 让管理器
        # 释放遮罩引用并恢复弹窗能力（它是唯一的「遮罩已结束」信号）。
        self._hide_toolbar()
        self.hide()
        self.screenshot_canceled.emit()
        self.close()
        logger.info(f'长截图完成：{image.width}×{image.height}，已切换到结果图预览')

    # ---- 输出与提示 ----

    def _save_capture_pixmap(self, pixmap, title='保存截图'):
        """统一走 capture_output：格式/质量/目录/模板/快速保存/保存后动作"""
        path = capture_output.save_pixmap(
            pixmap,
            fmt=self.capture_option('format', 'png'),
            quality=self.capture_option_int('jpg_quality', 90, 1, 100),
            directory=self.capture_option('save_dir', '') or None,
            template=self.capture_option('filename_template', ''),
            quick=self.capture_option_bool('quick_save'),
            parent=self, title=title)
        if path:
            action = self.capture_option('after_save', 'none')
            if action in ('copy', 'copy_close'):
                _clipboard().set_pixmap_later(pixmap, on_done=None)
            if action in ('close', 'copy_close'):
                QTimer.singleShot(0, self._cancel_screenshot)
        return path

    def _show_capture_toast(self, message, duration_ms=1800):
        self._capture_toast = message
        self.update()
        if self._toast_timer is None:
            self._toast_timer = QTimer(self)
            self._toast_timer.setSingleShot(True)
            self._toast_timer.timeout.connect(self._clear_capture_toast)
        self._toast_timer.start(duration_ms)

    def _clear_capture_toast(self):
        self._capture_toast = ''
        self.update()
