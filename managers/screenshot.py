#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
截图管理器
负责处理屏幕截图相关功能
包括屏幕区域选择、半透明遮罩等
"""

from concurrent import futures

import sys
import threading
import time

from PIL import ImageGrab
from PyQt5.QtCore import (Qt, QRect, QRectF, QPoint, QPointF, QSize, QTimer,
                          pyqtSignal)
from PyQt5.QtGui import QPainter, QPen, QColor, QCursor, QPixmap
from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                             QVBoxLayout, QWidget)

# 导入必要的模块
from . import capture_magnifier
from . import capture_output
from . import clipboard
from . import result_render
from . import vector_icons
from .capture_annotation import (
    DEFAULT_FONT_SIZE, DEFAULT_WIDTH, FONT_CHOICES, PRESET_COLORS, TOOL_SELECT,
    WIDTH_CHOICES)
from .capture_editor import CaptureEditor
from .capture_session import CaptureSessionMixin
from .capture_toolbar import CaptureToolbar
from .error_handler import error_handler
from .failure_toolbar import FailureToolbar
from .ocr import is_ocr_notice
from .overlay_toolbar import OverlayToolbar
from .pin_window import PinWindow
from .scroll_banner import ScrollCaptureBanner
from .qt_dispatcher import get_qt_app, qt_dispatcher
from . import telemetry
from .text_block import group_paragraphs
from .thread_pool import thread_pool_manager
from .translation import is_translation_failure

import logging

logger = logging.getLogger('screenshot-translation')

# 八向手柄下标 → 它所在的边集合，顺序与 ScreenshotWidget._mark_points
# 的 'handle' 分支一致（左上/右上/左下/右下/上中/下中/左中/右中）
_HANDLE_EDGE_MAP = (
    frozenset(('l', 't')), frozenset(('r', 't')),
    frozenset(('l', 'b')), frozenset(('r', 'b')),
    frozenset(('t',)), frozenset(('b',)),
    frozenset(('l',)), frozenset(('r',)),
)


class _RequestToken:
    """
    一次“选区 → 识别 → 翻译”请求的取消信号与整体时限

    后台任务跑完之前用户可能已经关掉遮罩或重画了选区：结果会被序号校验丢弃，
    但网络请求还在继续烧连接与额度，线程池 worker 也被占着。时限则是因为
    OCR 与翻译各有自己的重试与降级链，两段各自“合理”加起来就能到分钟级。
    """

    def __init__(self, budget_seconds):
        """
        Args:
            budget_seconds (float): 本次请求的总时限（秒）
        """
        self.cancel_event = threading.Event()
        self.deadline = time.monotonic() + budget_seconds

    def cancel(self):
        """标记本次请求不再需要"""
        self.cancel_event.set()

    @property
    def cancelled(self):
        """本次请求是否已被取消"""
        return self.cancel_event.is_set()


# 长截图控制横幅已拆分到 managers/scroll_banner.py：
# 它与"选区/识别/翻译"主流程没有耦合，只依赖进度对象与两个 Event。
# 这里保留旧私有名别名，外部脚本与测试若按原名引用仍然可用。
_ScrollCaptureBanner = ScrollCaptureBanner


def exterior_rects(container, inner):
    """
    计算 container 中除 inner 外的 4 块互补外接矩形（上/下/左/右，互不重叠）

    用于把选区外的冻结底图与暗角只画在选区外区域，避免每帧整屏铺两遍再重画选区。
    返回的矩形均为非空 QRect，坐标与 container/inner 同一坐标系。
    """
    outer = QRect(container)
    hole = QRect(inner).intersected(outer)
    if hole.isEmpty():
        return [outer]
    x1, y1, x2, y2 = outer.left(), outer.top(), outer.right(), outer.bottom()
    hx1, hy1, hx2, hy2 = hole.left(), hole.top(), hole.right(), hole.bottom()
    candidates = (
        QRect(x1, y1, x2 - x1 + 1, hy1 - y1),               # 上：通宽
        QRect(x1, hy2 + 1, x2 - x1 + 1, y2 - (hy2 + 1) + 1), # 下：通宽
        QRect(x1, hy1, hx1 - x1, hy2 - hy1 + 1),            # 左：与 hole 等高
        QRect(hx2 + 1, hy1, x2 - (hx2 + 1) + 1, hy2 - hy1 + 1),  # 右：与 hole 等高
    )
    return [r for r in candidates if r.width() > 0 and r.height() > 0]


def _is_mixed_dpr():
    """各显示器 devicePixelRatio 是否不一致（混合 DPI 环境）"""
    try:
        scales = {round(float(s.devicePixelRatio() or 1.0), 3)
                  for s in QApplication.screens()}
        return len(scales) > 1
    except Exception:
        return False


def _virtual_screen_metrics():
    """Win32 虚拟桌面 (x, y, w, h)（物理像素），失败返回 (0, 0, 0, 0)"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
                user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))
    except Exception:
        return (0, 0, 0, 0)


def _win32_physical_monitors():
    """
    用 EnumDisplayMonitors + GetMonitorInfoW 取各显示器物理像素矩形与可用工作区

    返回 [{'name': 设备名, 'rect': (l,t,r,b), 'work': (wl,wt,wr,wb)}, ...]，
    坐标与 ClientToScreen / GetWindowRect 处于同一物理屏幕坐标系；失败返回 []。
    """
    if sys.platform != 'win32':
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD),
                ('szDevice', wintypes.WCHAR * 32),
            ]

        user32 = ctypes.windll.user32
        rect_type = ctypes.CFUNCTYPE(
            ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
            ctypes.c_void_p, wintypes.LPARAM)
        monitors = []

        def _callback(hmon, _hdc, _lprc, _lparam):
            mi = MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(mi)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r, w = mi.rcMonitor, mi.rcWork
                monitors.append({
                    'name': str(mi.szDevice),
                    'rect': (r.left, r.top, r.right, r.bottom),
                    'work': (w.left, w.top, w.right, w.bottom),
                })
            return 1

        cb = rect_type(_callback)  # 持有引用直到 EnumDisplayMonitors 返回
        user32.EnumDisplayMonitors(None, None, cb, 0)
        return monitors
    except Exception as e:
        logger.debug(f"枚举物理显示器失败: {e}")
        return []


def desktop_bounds():
    """
    取遮罩要覆盖的桌面范围与抓拍方式

    有副屏时覆盖整个虚拟桌面（副屏在主屏左侧/上方时坐标可以为负），让整块桌面
    一起被冻结。各屏像素倍率一致时直接返回 Qt 逻辑并集；倍率不一致（混合 DPI）
    时同样覆盖全部显示器（返回逻辑并集作为初始几何），由遮罩在创建原生句柄后
    按物理像素虚拟屏做 Win32 位置校准与线性坐标映射（见 _calibrate_mixed_dpr）。

    Returns:
        tuple[QRect, bool] 或 None: (覆盖矩形（逻辑坐标）, 抓拍是否需要 all_screens)；
            取不到屏幕信息时返回 None
    """
    try:
        screens = QApplication.screens()
        if not screens:
            return None
        primary_geo = QRect((QApplication.primaryScreen() or screens[0]).geometry())
        scales = {round(float(s.devicePixelRatio() or 1.0), 3) for s in screens}
        if len(scales) > 1:
            union = QRect(primary_geo)
            for screen in screens:
                union = union.united(screen.geometry())
            logger.info(f"各显示器像素倍率不一致 {sorted(scales)}，"
                        f"按物理虚拟屏覆盖全部 {len(screens)} 块显示器并做坐标校准")
            return union, True
        union = QRect(primary_geo)
        for screen in screens:
            union = union.united(screen.geometry())
        logger.info(f"遮罩覆盖桌面 {union.width()}x{union.height()}"
                    f"（原点 {union.x()},{union.y()}，共 {len(screens)} 块屏幕）")
        return union, union != primary_geo
    except Exception as e:
        logger.warning(f"计算桌面范围失败，退回主屏: {e}")
        return None


class ScreenshotManager:
    """
    截图管理器类
    负责处理截图相关功能
    """

    # 一次“识别+翻译”的总时限（秒）：OCR 与翻译链共用，超了就丢弃后续尝试
    _REQUEST_BUDGET = 40.0

    def __init__(self):
        """
        初始化截图管理器
        """
        self.ocr_manager = None
        self.translation_manager = None
        self.config_manager = None
        # 截图窗口的强引用，防止显示后被GC回收
        self._screenshot_widget = None
        # 最近一次选区，供失败后原地重试
        self._last_request = None
        # 最近一次确认的选区（遮罩局部逻辑坐标），供「重复上次区域」截图
        self._last_region = None
        # 滚动截图的结束/取消令牌：遮罩关闭时让后台抓帧立刻收手
        self._scroll_finish = None
        self._scroll_cancel = None
        # 在途请求的取消令牌：新请求与遮罩关闭都要让旧的立刻收手
        self._inflight = []
        self._token_lock = threading.Lock()
        # 本次遮罩会话的埋点上下文（遮罩关闭时由遮罩自己 finish）
        self._session = None

    # ---- 在途请求的取消与时限 ----

    def _new_request_token(self):
        """
        开始一次新的在途请求，并把此前所有请求标记为取消

        旧请求的结果本来就会因选区序号对不上被丢弃，让它跑完只是白占线程池
        与网络额度；关遮罩后再按一次快捷键尤其如此。

        Returns:
            _RequestToken: 本次请求的令牌
        """
        token = _RequestToken(self._REQUEST_BUDGET)
        with self._token_lock:
            for pending in self._inflight:
                pending.cancel()
            self._inflight = [token]
        return token

    def _finish_request(self, token):
        """请求跑完（成功或失败）后摘掉令牌，不再对它发取消"""
        if token is None:
            return
        with self._token_lock:
            self._inflight = [pending for pending in self._inflight
                              if pending is not token]

    def _cancel_inflight(self):
        """遮罩关闭：在途的识别与翻译立刻收手"""
        with self._token_lock:
            pending, self._inflight = self._inflight, []
        for token in pending:
            token.cancel()

    def set_config_manager(self, config_manager):
        """
        设置配置管理器（遮罩参数从 [Overlay] 段读取）

        Args:
            config_manager: 配置管理器实例
        """
        self.config_manager = config_manager

    def set_managers(self, ocr_manager, translation_manager):
        """
        设置OCR管理器和翻译管理器

        Args:
            ocr_manager: OCR管理器实例
            translation_manager: 翻译管理器实例
        """
        self.ocr_manager = ocr_manager
        self.translation_manager = translation_manager

    def start_screenshot(self):
        """
        启动截图流程（框选后识别并翻译）
        """
        logger.info("启动截图流程")

        try:
            # 统一通过调度器保证截图窗口在主线程创建
            qt_dispatcher.dispatch_to_main_thread(self._run_screenshot)
        except Exception:
            # 打包后没有控制台，print_exc 那路等于什么都没留
            logger.exception("启动截图流程失败")

    def start_capture(self, preset=None):
        """
        启动纯截图流程：框选后进入编辑态（标注/取字/滚动截图/输出），不跑翻译

        Args:
            preset: None 交互框选；'fullscreen' 整屏；('window', (l,t,r,b))
                活动窗口（物理像素）；QRect 重复上次区域（局部逻辑坐标）
        """
        logger.info("启动截图流程（仅截图）")

        try:
            qt_dispatcher.dispatch_to_main_thread(
                self._run_screenshot, True, preset)
        except Exception:
            logger.exception("启动纯截图流程失败")

    def start_capture_fullscreen(self):
        """全屏截图：直接把整块虚拟桌面送进编辑态"""
        self.start_capture('fullscreen')

    def start_capture_window(self):
        """活动窗口截图：在遮罩立起来之前取前台窗口，避免抓到遮罩自己"""
        from .window_enum import get_foreground_window_rect
        rect = get_foreground_window_rect()
        if rect is None:
            logger.warning("取不到前台窗口，退回交互框选")
            self.start_capture()
            return
        self.start_capture(('window', rect))

    def start_capture_repeat(self):
        """重复上次框选区域；没有历史时退回交互框选"""
        if self._last_region is None:
            logger.info("没有上次的选区，退回交互框选")
            self.start_capture()
            return
        self.start_capture(self._last_region)

    def _run_screenshot(self, capture_only=False, preset=None):
        """
        运行截图流程
        确保在主线程中运行，避免Qt线程安全问题

        Args:
            capture_only (bool): True 时框选后跳过识别翻译
            preset: 预设选区（见 start_capture）
        """
        try:
            # 获取QApplication实例（非主线程不会新建）
            app = get_qt_app()
            if app is None:
                logger.error("无法获取QApplication实例，截图流程终止")
                return

            # 已有遮罩时再次按热键视为取消：否则新遮罩会把带暗角的屏幕当作背景截取。
            # 但引用也可能只是残留（此前关闭时没清掉，或是被外部销毁了），
            # 这种情况下按键不能被吞掉，否则用户看到的就是"快捷键没反应"
            if self._screenshot_widget is not None:
                if self._scroll_finish is not None:
                    # 长截图期间遮罩刻意隐藏，isVisible() 为 False：此时不能
                    # 另起一个遮罩（抓帧还在跑）。把这次热键当成「完成长
                    # 截图」：置位结束事件，让后台任务按原路径收手并回投结果，
                    # 恢复遮罩/清在途标记只走那一处。
                    # 这样即使横幅因选区过大没显示，也有恒定的结束入口。
                    logger.info("长截图进行中，本次热键作为完成长截图处理")
                    self._scroll_finish.set()
                    return
                if self._widget_is_live(self._screenshot_widget):
                    widget = self._screenshot_widget
                    opened_ts = getattr(widget, '_opened_ts', None)
                    if opened_ts is not None:
                        try:
                            elapsed = time.monotonic() - float(opened_ts)
                        except (TypeError, ValueError):
                            elapsed = 1.0
                        if elapsed < 0.35:
                            # 双击托盘图标 / 连按热键的第二击会走 start_screenshot
                            # 到这里（toggle 取消），此时第一击的遮罩才刚弹出来。
                            # 用户不可能在刚看清遮罩前就想取消，忽略这次重复触发。
                            # Esc、右键取消、关闭按钮与已有选区的取消都直接走
                            # widget 自身的 screenshot_canceled / _cancel_screenshot
                            # 信号链（_release_screenshot_widget），不经过本分支，
                            # 所以明确取消操作绝不会被这里拦住。
                            logger.info("忽略遮罩刚弹出 %.3fs 内的重复截图触发", elapsed)
                            try:
                                widget.activateWindow()
                                widget.raise_()
                            except RuntimeError:
                                pass
                            return
                    logger.info("截图遮罩已显示，本次热键作为取消处理")
                    self._release_screenshot_widget()
                    return
                logger.warning("发现残留的截图窗口引用，已丢弃并继续本次截图")
                self._screenshot_widget = None
                self._last_request = None

            # 本次会话的埋点上下文：一次遮罩一条事件，阶段耗时与结果分类都记在它上面
            preset_kind = 'interactive'
            if preset == 'fullscreen':
                preset_kind = 'fullscreen'
            elif isinstance(preset, tuple) and preset and preset[0] == 'window':
                preset_kind = 'window'
            elif preset is not None:
                preset_kind = 'repeat'
            self._session = telemetry.start_session(
                'capture' if capture_only else 'translate',
                preset=preset_kind)
            self._session.begin('overlay')

            # 创建截图窗口，保留强引用避免被GC回收；传入配置以读取遮罩参数
            self._screenshot_widget = ScreenshotWidget(
                config_manager=self.config_manager, capture_only=capture_only,
                preset=preset)
            # 埋点会话在构造之后再挂上去：测试里的假遮罩不必跟着改签名
            try:
                self._screenshot_widget._telemetry = self._session
            except AttributeError:
                logger.debug("遮罩不支持埋点会话，本次不记录会话事件")

            # 连接信号
            widget = self._screenshot_widget
            widget.region_selected.connect(self._on_region_selected)
            widget.retranslate_requested.connect(self._request_retranslate)
            widget.retry_requested.connect(self._on_retry_requested)
            widget.screenshot_canceled.connect(self._release_screenshot_widget)
            widget.region_committed.connect(self._on_region_committed)
            widget.ocr_requested.connect(self._on_ocr_requested)
            widget.scroll_requested.connect(self._on_scroll_requested)

            # 显示截图窗口：遮罩自己已经把几何设成整个桌面，跨屏时只能用 show()
            # （showFullScreen 只会把窗口铺满它所在的那一块显示器）
            if self._screenshot_widget.covers_multiple_screens():
                self._screenshot_widget.show()
            else:
                self._screenshot_widget.showFullScreen()
            # 遮罩必须抢到键盘焦点，ESC/Enter 等按键才会送到 keyPressEvent，
            # 否则遮罩只能靠鼠标操作退出
            self._screenshot_widget.activateWindow()
            self._screenshot_widget.raise_()
            self._screenshot_widget.setFocus()

            if self._session is not None:
                self._session.end('overlay')
                self._session.begin('select')
                try:
                    self._session.set(
                        screens=len(self._screenshot_widget._screen_rects or []),
                        cover_all=bool(
                            self._screenshot_widget._cover_all_screens),
                        grab_scale=round(
                            float(self._screenshot_widget._grab_scale or 1.0), 3))
                except AttributeError:
                    # 假遮罩/精简遮罩没有这些属性：环境信息缺失不影响主流程
                    logger.debug("遮罩未暴露屏幕信息，埋点跳过环境字段")

            logger.info("截图窗口已显示")
            # 遮罩是全屏置顶窗口：此时弹模态错误框会把用户卡在
            # “遮罩关不掉、框又看不见”的位置，失败文案改由遮罩内展示
            error_handler.set_modal_allowed(False)
            # 不在此处调用 app.exec_()：主事件循环已在运行，嵌套调用会立即返回
        except Exception as e:
            logger.exception(f"截图流程失败: {e}")
            pending = self._screenshot_widget
            if pending is None or not self._widget_is_live(pending):
                # 遮罩没能立起来，恢复弹窗（否则错误提示从此静默）
                error_handler.set_modal_allowed(True)
                session, self._session = self._session, None
                if session is not None and not session.finished:
                    session.finish(outcome='abandoned',
                                   close_reason='destroyed')

    @staticmethod
    def _widget_is_live(widget):
        """
        遮罩窗口是否仍然有效（未被销毁且正在显示）

        Args:
            widget: 截图窗口实例

        Returns:
            bool: 底层 C++ 对象已销毁或窗口不可见时返回 False
        """
        try:
            return bool(widget.isVisible())
        except RuntimeError:
            # 已销毁的包装对象：访问任何属性都会抛 RuntimeError
            return False

    def _release_screenshot_widget(self):
        """关闭并释放截图窗口引用（窗口已被销毁时可安全调用）"""
        # 长截图是独立后台任务，遮罩一关就没有结果去处了，直接丢弃
        if self._scroll_cancel is not None:
            self._scroll_cancel.set()
        self._scroll_finish = None
        self._scroll_cancel = None
        # 遮罩都没了，在途的识别与翻译再无去处，立刻让它们收手
        self._cancel_inflight()
        # 全屏遮罩不在了，错误提示可以正常弹窗
        error_handler.set_modal_allowed(True)
        widget = self._screenshot_widget
        self._screenshot_widget = None
        self._last_request = None
        session, self._session = self._session, None
        if widget is not None:
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                logger.debug("截图窗口已被销毁，跳过关闭")
        # 兜底收尾：正常路径下遮罩在发信号/关闭之前已经 finish 过（幂等，不会写两条），
        # 这里只保证"遮罩没能立起来/已被销毁"时事件不会悬着不落盘
        if session is not None and not session.finished:
            session.finish(outcome='abandoned', close_reason='destroyed')

    _MAX_BLOCK_REQUESTS = 8   # 逐块翻译的请求数上限，超过则退回整段翻译
    _BLOCK_TRANSLATE_WORKERS = 4  # 逐块兜底翻译的并发数（上限受块数约束）

    def _submit_or_fail(self, widget, func, *args):
        """
        提交后台任务，线程池拒收时当场给出可重试提示

        submit 返回 None 意味着没有任何线程会来回投结果：不处理的话遮罩
        就停在小转圈上转个没完，用户只能 ESC 重来。

        Args:
            widget: 当前遮罩窗口
            func (Callable): 池线程里跑的函数
            *args: 传给 func 的参数

        Returns:
            bool: 是否提交成功
        """
        if thread_pool_manager.submit(func, *args) is not None:
            return True
        logger.warning("后台任务提交失败（线程池不可用或已关闭）")
        session = getattr(self, '_session', None)
        if session is not None:
            session.mark_outcome('submit_failed')
            session.count('submit_failed')
        widget.show_failure('后台任务无法启动，请按 R 重试')
        return False

    def _on_region_selected(self, image, region):
        """
        遮罩选区确定：后台识别与翻译，结果回投到遮罩内展示

        Args:
            image (PIL.Image.Image): 选区图像（物理像素）
            region (QRect): 选区在屏幕上的逻辑矩形
        """
        logger.info("选区已确定，后台执行OCR与翻译")
        widget = self._screenshot_widget
        if widget is None:
            return
        if self._session is not None:
            self._session.end('select')
            self._session.begin('ocr')
            self._session.set(
                region_w=int(region.width()), region_h=int(region.height()),
                image_w=int(getattr(image, 'width', 0) or 0),
                image_h=int(getattr(image, 'height', 0) or 0))
        self._last_request = (image, region)
        target_lang = widget.current_target_lang()
        self._submit_or_fail(
            widget, self._process_region, widget, image, region, target_lang,
            False, widget.current_request_id(), self._new_request_token())

    def _on_region_committed(self, rect):
        """记下本次确认的选区，供「重复上次区域」直接复用"""
        try:
            self._last_region = QRect(rect)
        except Exception:
            self._last_region = None

    # ---- 纯截图专项：OCR 取字 / 滚动截图 ----
    # 两者都跑在线程池里，结果回投主线程；遮罩关闭后迟到结果按序号丢弃。

    def _on_ocr_requested(self, image):
        widget = self._screenshot_widget
        if widget is None or image is None:
            return
        if self._session is not None:
            self._session.count('capture_ocr')
        request_id = widget.current_request_id()
        if thread_pool_manager.submit(
                self._run_ocr, widget, image, request_id) is None:
            logger.warning("OCR 取字任务提交失败")
            widget.on_ocr_finished('')
            return
        widget.set_capture_busy(True)

    def _run_ocr(self, widget, image, request_id):
        try:
            from . import capture_ocr
            # 复用主应用的 OCRManager，省掉一次模型加载且不碰网络
            text = capture_ocr.extract_text(image,
                                            ocr_manager=self.ocr_manager)
        except Exception:
            logger.exception("本地 OCR 取字失败")
            text = ''
        try:
            qt_dispatcher.dispatch_to_main_thread(
                self._apply_ocr_result, widget, text, request_id)
        except Exception:
            # 连回投都失败时遮罩的忙碌态由 widget 上的超时兜底复位
            logger.exception("本地 OCR 取字结果回投失败")

    def _apply_ocr_result(self, widget, text, request_id):
        if widget is None or widget is not self._screenshot_widget:
            return
        try:
            if request_id == widget.current_request_id():
                widget.on_ocr_finished(text)
        except RuntimeError:
            logger.debug("遮罩已销毁，丢弃迟到的 OCR 结果")

    def _on_scroll_requested(self, context, image):
        widget = self._screenshot_widget
        if widget is None or image is None:
            return
        if self._session is not None:
            self._session.count('scroll_capture')
        from .capture_scroll import POLL_MS, ScrollProgress
        request_id = widget.current_request_id()
        options = {
            'poll_ms': widget.capture_option_int('scroll_poll_ms', POLL_MS,
                                                 40, 1000),
            'max_height': widget.capture_option_int(
                'scroll_max_height', 12000, 1000, 40000),
        }
        finish_event = threading.Event()
        cancel_event = threading.Event()
        progress = ScrollProgress(image.height)
        self._scroll_finish = finish_event
        self._scroll_cancel = cancel_event
        # 长截图轮询可持续数分钟：若占着全局 4 线程业务池的一个 worker，
        # 用户点翻译/OCR 可用 worker 就少一个。改用专用 daemon 线程运行。
        try:
            thread = threading.Thread(
                target=self._run_scroll,
                args=(widget, context, image, request_id, options,
                      finish_event, cancel_event, progress),
                name='long-scroll-capture', daemon=True)
            thread.start()
        except Exception:
            logger.exception("滚动截图专用线程启动失败")
            self._scroll_finish = None
            self._scroll_cancel = None
            widget.on_scroll_finished(None)
            return
        widget.show_scroll_banner(finish_event, cancel_event, progress)

    def _run_scroll(self, widget, context, image, request_id, options,
                    finish_event, cancel_event, progress):
        try:
            from . import capture_scroll
            long_image = capture_scroll.capture_scrolling(
                context, image, finish_event=finish_event,
                cancel_event=cancel_event, progress=progress, **options)
        except Exception:
            logger.exception("滚动截图失败")
            long_image = None
        try:
            qt_dispatcher.dispatch_to_main_thread(
                self._apply_scroll_result, widget, long_image, request_id,
                cancel_event, False, progress)
        except Exception:
            logger.exception("滚动截图结果回投失败")
            # 回投不出去时 _apply_scroll_result 永远不会跑：令牌必须当场作废
            # （只作废本轮的，别误清新一轮），否则 _run_screenshot 会把此后
            # 所有截图热键当成「滚动中」一直吞掉。
            if self._scroll_cancel is cancel_event:
                self._scroll_finish = None
                self._scroll_cancel = None
            try:
                # 再试一次把恢复动作投回主线程；若连这次都失败（事件循环已
                # 退出），就只能靠 widget 上的兜底定时器复位编辑态了。
                qt_dispatcher.dispatch_to_main_thread(
                    self._apply_scroll_result, widget, None, request_id,
                    cancel_event, True)
            except Exception:
                logger.exception("滚动截图恢复调度再次失败")

    def _apply_scroll_result(self, widget, long_image, request_id, cancel_event,
                             force=False, progress=None):
        # 先校验归属：迟到的旧结果不能把新一轮滚动的令牌清掉。
        # 只比 widget 不够——同一个遮罩上先取消再开一轮长截图时，widget 仍是
        # 同一个，旧结果到达就会把新轮的 finish/cancel 令牌清空，此后「完成」
        # 与「取消」都失灵。令牌身份才是这一轮的唯一凭据。
        if widget is None or widget is not self._screenshot_widget:
            return
        # force 只用于「回投失败后当场清过令牌」的兜底恢复
        if not force and self._scroll_cancel is not cancel_event:
            logger.debug("迟到的长截图结果，保留新一轮的滚动令牌")
            return
        # 任务已收手：清掉在途标记
        self._scroll_finish = None
        self._scroll_cancel = None
        try:
            if request_id == widget.current_request_id():
                # 通过属性传递「是否因上限提前截断」，保持 on_scroll_finished
                # 既有 (image, canceled=False) 签名兼容外部调用与测试桩
                widget._scroll_truncated = bool(
                    getattr(progress, 'truncated', False))
                widget.on_scroll_finished(long_image,
                                          canceled=cancel_event.is_set())
        except RuntimeError:
            logger.debug("遮罩已销毁，丢弃迟到的滚动截图结果")

    def _on_retry_requested(self):
        """失败后按 R 重试：重走完整链路并跳过翻译缓存"""
        widget = self._screenshot_widget
        if widget is None or self._last_request is None:
            return
        image, region = self._last_request
        logger.info("按用户请求重试识别与翻译")
        if self._session is not None:
            self._session.count('retry')
            self._session.begin('ocr')
        widget.set_result_busy(True)
        self._submit_or_fail(
            widget, self._process_region, widget, image, region,
            widget.current_target_lang(), True, widget.current_request_id(),
            self._new_request_token())

    def _request_retranslate(self, target_lang, force_refresh):
        """
        工具条触发重新翻译：只重走翻译，不重新OCR

        Args:
            target_lang (str 或 None): 目标语言
            force_refresh (bool): 是否跳过翻译缓存
        """
        widget = self._screenshot_widget
        if widget is None or not widget.has_result():
            return
        payload = widget.current_payload()
        if self._session is not None:
            self._session.count('retranslate')
            self._session.begin('translate')
        widget.set_result_busy(True)
        self._submit_or_fail(
            widget, self._retranslate, widget, payload, target_lang,
            force_refresh, self._new_request_token())

    def _retranslate(self, widget, payload, target_lang, force_refresh, token=None):
        """在池线程重走翻译链路，完成后回主线程更新结果"""
        updated = dict(payload)
        updated['target_lang'] = self._effective_lang(target_lang)
        session = self._session
        stats = {}
        try:
            updated['translated_text'] = self._translate_all(
                payload['original_text'], target_lang, force_refresh, token,
                stats=stats)
            # 把整段译文传给行级对齐：重译（跳过缓存）时不再重复请求同一段文本
            updated['block_texts'] = self._translate_blocks(
                payload['blocks'], payload['original_text'], target_lang,
                force_refresh, whole=updated['translated_text'], token=token)
            updated['error'] = self._translation_failure_message(
                updated['translated_text'], updated['block_texts'])
            updated['outcome'] = (
                'translate_failed' if updated['error'] else 'success')
            if updated['error']:
                updated['diagnosis'] = self._translation_diagnosis(stats)
        except Exception as e:
            logger.error(f"重新翻译失败: {e}")
            updated['error'] = str(e)
            updated['outcome'] = 'error'
            updated['diagnosis'] = f"异常类型：{type(e).__name__}"
        finally:
            self._finish_request(token)
            if session is not None:
                session.end('translate')
                session.set(
                    translated=len(updated.get('block_texts') or []),
                    cache_hit=stats.get('cache_hit'),
                    served_by=stats.get('served_by'),
                    used_fallback=stats.get('used_fallback'),
                    target_lang=updated.get('target_lang'))
        if token is not None and token.cancelled:
            logger.info("请求已被取消，不回投重译结果")
            return
        qt_dispatcher.dispatch_to_main_thread(self._apply_result, widget, updated)

    @staticmethod
    def _notify_loading_stage(widget, stage):
        """把加载阶段切到主线程（遮罩不支持该接口时静默跳过）"""
        setter = getattr(widget, 'set_loading_stage', None)
        if setter is None:
            return
        try:
            qt_dispatcher.dispatch_to_main_thread(setter, stage)
        except Exception as e:
            logger.debug(f"切换加载阶段失败: {e}")

    def _ocr_diagnosis(self, ocr_info=None):
        """识别侧的诊断行：引擎 + 是否做过放大重试"""
        engine = '本地 RapidOCR'
        manager = self.ocr_manager
        name = getattr(manager, 'ocr_type', '') if manager is not None else ''
        if name and name != 'rapidocr':
            engine = name
        parts = [f"引擎：{engine}"]
        if (ocr_info or {}).get('upscale_retried'):
            parts.append('已自动放大 2 倍重试')
        return ' · '.join(parts)

    def _translation_diagnosis(self, stats=None):
        """
        翻译侧的诊断行：接口 / 降级 / 免费兜底 / 本次是否已降级

        失败卡片上最有用的一句话是"走的哪个接口、有没有降级"——用户能立刻
        判断是接口挂了还是配置错了，而不是只看到一句"网络不可用"。
        """
        manager = self.translation_manager
        api = (getattr(manager, 'api_type', '') or '未配置') if manager else '未就绪'
        fallback = (getattr(manager, 'fallback_api_type', '') or '未配置') \
            if manager else '未就绪'
        free = '开' if getattr(manager, 'allow_free_fallback', False) else '关'
        parts = [f"接口 {api}", f"降级 {fallback}", f"免费兜底 {free}"]
        if (stats or {}).get('used_fallback'):
            parts.append('本次已走降级')
        return ' · '.join(parts)

    def _apply_result(self, widget, payload):
        """把结果交给遮罩展示；遮罩已关闭或选区已重画时直接丢弃"""
        if self._screenshot_widget is not widget:
            logger.info("遮罩已关闭，丢弃迟到的识别结果")
            return
        if payload.get('request_id') != widget.current_request_id():
            logger.info("选区已重新框选，丢弃过期识别结果")
            return
        if self._session is not None:
            self._session.mark_outcome(payload.get('outcome'))
        if payload.get('error'):
            self._show_failure_payload(widget, payload)
        else:
            widget.show_result(payload)

    @staticmethod
    def _show_failure_payload(widget, payload):
        """把失败现场（原因/诊断/原文/标题）交给遮罩；旧遮罩只认一个参数时退化"""
        original = payload.get('original_text') or ''
        # 只有真的识别出了行块，原文才值得复制；提示文本不算原文
        if not payload.get('blocks'):
            original = ''
        try:
            widget.show_failure(
                payload['error'], diagnosis=payload.get('diagnosis'),
                original_text=original,
                title=payload.get('failure_title') or '处理失败')
        except TypeError:
            # 精简遮罩（测试替身）只实现了 show_failure(message)
            widget.show_failure(payload['error'])

    def _process_region(self, widget, image, region, target_lang, force_refresh,
                        request_id=None, token=None):
        """
        在池线程完成识别与翻译，任何异常都转成失败提示回投主线程

        Args:
            widget: 发起本次请求的遮罩窗口
            image (PIL.Image.Image): 选区图像
            region (QRect): 选区屏幕矩形
            target_lang (str 或 None): 目标语言，None 用全局配置
            force_refresh (bool): 是否跳过翻译缓存
            request_id (int 或 None): 发起请求时的选区序号
            token (_RequestToken 或 None): 本次请求的取消/时限令牌
        """
        payload = {
            'original_text': '', 'translated_text': '', 'blocks': [],
            'block_texts': [], 'image': image, 'region': region,
            'languages': self._target_languages(),
            'target_lang': self._effective_lang(target_lang),
            'request_id': request_id, 'error': None,
            'outcome': None,
        }
        session = self._session
        stats = {}
        ocr_info = {}
        try:
            original_text, blocks = self._recognize(image, token, info=ocr_info)
            payload['original_text'] = original_text
            payload['blocks'] = blocks
            if session is not None:
                session.end('ocr')
                session.set(blocks=len(blocks),
                            ocr_chars=len(original_text or ''))
            # OCR 降级提示（图里没字/引擎不可用）是给用户看的话，不是原文：
            # 送翻译只会白等一次网络请求，还会把提示文本当译文展示
            if is_ocr_notice(original_text):
                empty = self._is_empty_ocr(original_text)
                payload['outcome'] = 'empty' if empty else 'ocr_failed'
                # 空结果不再是"静默展示原图"：给出原因、可行动建议与兜底动作
                payload['error'] = (
                    '没有识别到文字：请框住更大的区域，或换一块文字更清晰的画面'
                    if empty else original_text)
                payload['failure_title'] = '未识别到文字' if empty else '识别不可用'
                payload['diagnosis'] = self._ocr_diagnosis(ocr_info)
                qt_dispatcher.dispatch_to_main_thread(
                    self._apply_result, widget, payload)
                return
            if token is not None and token.cancelled:
                logger.info("遮罩已关闭，放弃本次识别结果的后半段流程")
                if session is not None:
                    session.mark_outcome('canceled')
                return
            if session is not None:
                session.begin('translate')
            self._notify_loading_stage(widget, 'translate')
            payload['translated_text'] = self._translate_all(
                original_text, target_lang, force_refresh, token, stats=stats)
            payload['block_texts'] = self._translate_blocks(
                blocks, original_text, target_lang, force_refresh,
                whole=payload['translated_text'], token=token)
            # 一条译文都没拿到时不能"展示原图"蒙过去：按失败处理，给可重试卡片
            payload['error'] = self._translation_failure_message(
                payload['translated_text'], payload['block_texts'])
            payload['outcome'] = (
                'translate_failed' if payload['error'] else 'success')
            if payload['error']:
                payload['diagnosis'] = self._translation_diagnosis(stats)
        except Exception as e:
            error_handler.handle_error(e, "截图处理")
            payload['error'] = str(e)
            payload['outcome'] = 'error'
            payload['diagnosis'] = f"异常类型：{type(e).__name__}"
        finally:
            self._finish_request(token)
            if session is not None:
                session.end('translate')
                session.set(
                    translated=len(payload.get('block_texts') or []),
                    cache_hit=stats.get('cache_hit'),
                    served_by=stats.get('served_by'),
                    used_fallback=stats.get('used_fallback'),
                    target_lang=payload.get('target_lang'))

        if token is not None and token.cancelled:
            logger.info("请求已被取消，不回投结果")
            if session is not None:
                session.mark_outcome('canceled')
            return
        qt_dispatcher.dispatch_to_main_thread(self._apply_result, widget, payload)

    def _recognize(self, image, token=None, info=None):
        """
        识别选区：优先拿带坐标的行块

        Args:
            image (PIL.Image.Image): 选区图像
            token (_RequestToken 或 None): 本次请求的取消/时限令牌
            info (dict 或 None): 可选的就地回填字典，记录本次是否做过放大重试

        Returns:
            tuple[str, list[TextBlock]]: (整段文本, 行块列表)
        """
        if self.ocr_manager is None:
            return '[未初始化OCR管理器]', []
        deadline = token.deadline if token is not None else None
        cancel_event = token.cancel_event if token is not None else None
        text, blocks = self.ocr_manager.perform_ocr_with_blocks(
            image, deadline, cancel_event)
        if self._is_empty_ocr(text):
            upscaled = self._upscale_for_retry(image)
            if upscaled is not None:
                # 小字号/低对比度是空结果最常见的原因：放大一倍再试一次，
                # 比让用户自己猜"是不是框太小"要省事得多
                logger.info("首次识别未找到文字，放大 2 倍重试一次")
                if self._session is not None:
                    self._session.count('ocr_upscale_retry')
                if info is not None:
                    info['upscale_retried'] = True
                retry_text, retry_blocks = self.ocr_manager.perform_ocr_with_blocks(
                    upscaled, deadline, cancel_event)
                if not is_ocr_notice(retry_text):
                    text, blocks = retry_text, [
                        self._scale_block(block, 0.5) for block in retry_blocks]
                    logger.info(f"放大重试成功：{len(text)} 字符，{len(blocks)} 行块")
        logger.info(f"OCR完成：{len(text)} 字符，{len(blocks)} 行块")
        return text, blocks

    @staticmethod
    def _is_empty_ocr(text):
        """本次识别是否只是"图里没字"（区别于引擎不可用/识别报错）"""
        return bool(text) and '未识别到文字' in text

    @staticmethod
    def _upscale_for_retry(image):
        """把选区图放大 2 倍供重试；图太大或失败时返回 None（不重试）"""
        try:
            width, height = image.size
            if width <= 0 or height <= 0:
                return None
            # 放大后总像素超过 1600 万就没必要了：识别耗时与内存都会明显上升
            if width * height * 4 > 16_000_000:
                return None
            from PIL import Image
            return image.resize((width * 2, height * 2), Image.LANCZOS)
        except Exception as e:
            logger.debug(f"放大重试图准备失败: {e}")
            return None

    @staticmethod
    def _scale_block(block, factor):
        """把放大图上的行块坐标缩回原图坐标系"""
        from .text_block import TextBlock
        return TextBlock(
            block.text, block.left * factor, block.top * factor,
            max(1, int(round(block.width * factor))),
            max(1, int(round(block.height * factor))))

    def _translate_all(self, text, target_lang, force_refresh=False, token=None,
                       stats=None):
        """翻译整段文本，失败时返回空串而不抛出"""
        if self.translation_manager is None or not (text or '').strip():
            return ''
        try:
            kwargs = {}
            if token is not None:
                # 共用同一条链的时限与取消信号：逐块并发翻译时不会各等各的
                kwargs['cancel_event'] = token.cancel_event
                kwargs['deadline'] = token.deadline
            if stats is not None:
                kwargs['stats'] = stats
            return self.translation_manager.perform_translation(
                text, force_refresh=force_refresh, target_lang=target_lang,
                **kwargs)
        except Exception as e:
            logger.error(f"翻译失败: {e}")
            return ''

    def _translation_failure_message(self, whole, block_texts):
        """
        判定本次到底有没有拿到可用译文

        降级链全失败时 perform_translation 返回的是 "[翻译失败 …]" 标记文本，
        原样贴回选区看起来就像译文；这里把它归为失败，改走可重试的失败卡片。

        Args:
            whole (str): 整段译文（可能是失败标记）
            block_texts (list[str]): 行级译文

        Returns:
            str 或 None: 全部失败时给失败文案，任一处有真译文时返回None
        """
        candidates = [whole] + [t for t in (block_texts or []) if t]
        if any(t.strip() and not is_translation_failure(t) for t in candidates):
            return None
        if any(is_translation_failure(t) for t in candidates):
            return '翻译失败：所有接口都没有返回译文'
        return None

    def _translate_blocks(self, blocks, full_text, target_lang, force_refresh=False,
                          whole=None, token=None):
        """
        行级译文：整段一次请求后按行对齐，对不齐时逐块请求兜底

        Args:
            blocks (list[TextBlock]): 行块列表
            full_text (str): 整段原文（行块拼接）
            target_lang (str 或 None): 目标语言
            force_refresh (bool): 是否跳过翻译缓存
            whole (str 或 None): 已算好的整段译文；None 时自行请求
            token (_RequestToken 或 None): 本次请求的取消/时限令牌

        Returns:
            list[str]: 与 blocks 等长的译文；拿不到对齐结果时返回[]
        """
        if not blocks or self.translation_manager is None:
            return []

        if whole is None:
            whole = self._translate_all(full_text, target_lang, force_refresh, token)
        # 失败标记不参与按行对齐：单块选区时它"行数正好相等"，会被当译文贴上原文
        if is_translation_failure(whole):
            whole = ''
        lines = [line.strip() for line in (whole or '').splitlines() if line.strip()]
        if len(lines) == len(blocks):
            return lines

        if len(blocks) > self._MAX_BLOCK_REQUESTS:
            logger.info(f"译文行数 {len(lines)} 与块数 {len(blocks)} 不符，"
                        f"超过逐块请求上限，降级为整体气泡展示")
            return []

        logger.info(f"译文行数 {len(lines)} 与块数 {len(blocks)} 不符，改为逐块翻译")
        return self._translate_blocks_parallel(blocks, target_lang, force_refresh, token)

    def _translate_blocks_parallel(self, blocks, target_lang, force_refresh, token=None):
        """
        逐块翻译并发执行（返回值与 blocks 等长，顺序不变）

        块与块之间没有依赖，串行发 8 个请求实测要 2.1 秒，并发后压到
        0.8 秒左右；请求共用同一个 requests.Session，连接池可复用。
        这里自建临时线程池而不用全局池：本方法本身就跑在全局池的工作线程里，
        从池里再提交并等待会把自己的 worker 占死。

        Args:
            blocks (list[TextBlock]): 行块列表
            target_lang (str 或 None): 目标语言
            force_refresh (bool): 是否跳过翻译缓存
            token (_RequestToken 或 None): 本次请求的取消/时限令牌

        Returns:
            list[str]: 与 blocks 等长的译文；单块失败时为对应的空串
        """
        if not blocks:
            return []

        def translate(block):
            """单块翻译：失败只影响这一块，不拖垮整次结果"""
            if token is not None and token.cancelled:
                return ''
            try:
                result = self._translate_all(
                    block.text, target_lang, force_refresh, token)
                # 失败标记贴到图上就是一行 "[翻译失败 …]"，用户会以为是译文
                return '' if is_translation_failure(result) else result
            except Exception as e:
                logger.warning(f"行块翻译失败: {e}")
                return ''

        workers = min(len(blocks), self._BLOCK_TRANSLATE_WORKERS)
        if workers <= 1:
            return [translate(block) for block in blocks]
        # 优先走 TranslationManager 的常驻逐块池：worker 固定复用，其 thread-local
        # Session 数量有上限且 keep-alive 生效；每次自建临时池会让短命线程的
        # Session 不断堆积在 TranslationManager._sessions 里直到进程退出。
        map_pool = getattr(self.translation_manager, 'map_in_block_pool', None)
        if callable(map_pool):
            return map_pool(translate, blocks, workers)
        with futures.ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(translate, blocks))

    def _effective_lang(self, target_lang):
        """请求未指定语言时回填全局配置，供工具条正确显示当前语言"""
        if target_lang:
            return target_lang
        if self.translation_manager is not None:
            return getattr(self.translation_manager, 'target_lang', None)
        return None

    def _target_languages(self):
        """可选目标语言列表 (代码, 显示名)"""
        try:
            if self.translation_manager:
                return self.translation_manager.get_target_languages()
        except Exception:
            pass
        from .providers.base import TARGET_LANGUAGES
        return TARGET_LANGUAGES

class ScreenshotWidget(CaptureSessionMixin, QWidget):
    """
    截图窗口类
    负责显示半透明遮罩和处理鼠标事件
    参考snipaste的截图效果
    """

    # 信号：选区确定（携带选区图像与屏幕矩形）
    region_selected = pyqtSignal(object, object)
    # 信号：请求重新翻译（目标语言, 是否跳过缓存）
    retranslate_requested = pyqtSignal(object, bool)
    # 信号：失败后请求重试
    retry_requested = pyqtSignal()
    # 信号：截图取消
    screenshot_canceled = pyqtSignal()
    # 信号：选区已确认（携带遮罩局部逻辑矩形），供「重复上次区域」
    region_committed = pyqtSignal(object)
    # 信号：请求本地 OCR 取字（携带选区原图）
    ocr_requested = pyqtSignal(object)
    # 信号：请求长截图（携带抓帧上下文与首帧图）
    scroll_requested = pyqtSignal(object, object)

    def __init__(self, config_manager=None, capture_only=False, preset=None,
                 telemetry_session=None, grab_desktop=True):
        """
        初始化截图窗口

        Args:
            config_manager: 配置管理器实例，读取 [Overlay] / [Capture] 段参数；
                不传时使用默认值
            capture_only (bool): True 时框选后进入编辑态，不发起识别与翻译
            preset: 预设选区（见 ScreenshotManager.start_capture）
            telemetry_session: 本次遮罩的埋点会话（telemetry.Session）；
                不传时用一个只计时不落盘的空会话，接口保持一致
            grab_desktop: False 时跳过真实桌面抓拍（供离屏渲染测试注入合成底图）
        """
        super().__init__()
        self.capture_only = bool(capture_only)
        self.config_manager = config_manager
        self._preset = preset
        # 埋点会话：遮罩自己负责 finish（取消 / 看完关闭 / 复制后收起），
        # 这样结束原因才准确；管理器只在遮罩没能立起来时兜底收尾
        self._telemetry = telemetry_session or telemetry.NullSession(
            'capture' if capture_only else 'translate',
            telemetry.new_session_id())

        # 纯截图编辑态
        self._capture_edit = False
        self._capture_editor = None
        self._capture_toolbar = None
        self._capture_busy = False
        # 长截图期间遮罩隐藏，靠这条横幅给进度与完成/取消入口
        self._scroll_banner = None
        # 后台结果没回投时的兜底复位（子 QTimer，随窗口一起销毁）
        self._capture_watchdog = None
        # 框选辅助：光标位置、窗口悬停高亮、按下点（区分单击选窗口）
        self._cursor_pos = QPoint()
        self._window_hover_rect = None
        self._press_pos = None
        # 轻量状态提示（OCR/滚动截图结果）
        self._capture_toast = ''
        self._toast_timer = None
        # 防双击/连按热键把刚弹出的遮罩误关：记录遮罩建立时间，初始短暂窗口内
        # 的微选区不触发取消；滚轮切模式做节流避免触控板一次拨动连跳多档
        self._opened_ts = time.monotonic()
        self._last_wheel_mode_ts = 0.0
        # 角标（选区四角标记 / 结果态手柄）的悬停放大动画
        self._hover_mark = None
        self._hover_mark_progress = 0.0
        # 鼠标悬浮命中的选区边（'l'/'r'/'t'/'b'）与边线高亮进度。
        # 手柄只是八个点，真正能抓的是整条边：边线要有自己的反馈，
        # 否则鼠标停在边线中段时只有光标变、看不出这里可以拖。
        self._hover_edges = frozenset()
        self._edge_progress = 0.0
        self._hover_timer = None
        # 滚轮连调线宽/字号时攒一下再落盘
        self._pref_timer = None

        # 设置窗口属性
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        # 不使用 setWindowOpacity：它会把挖空的选区一起压暗。
        # 暗角亮度完全由 paintEvent 里绘制的半透明层控制，选区保持原屏亮度。
        self.setAttribute(Qt.WA_TranslucentBackground)
        # 无边框窗口默认 NoFocus，收不到按键；设为 StrongFocus 才能响应 ESC 退出
        self.setFocusPolicy(Qt.StrongFocus)

        # 从配置读取可调参数（缺失/非法时回退默认值）
        self._dim_opacity = self._read_int_config(
            config_manager, 'dim_opacity', self._DEFAULT_DIM_OPACITY,
            lo=0, hi=180)
        self._snap_threshold = self._read_int_config(
            config_manager, 'snap_threshold', self._DEFAULT_SNAP_THRESHOLD,
            lo=0, hi=48)

        # 初始化变量
        self.begin = QPoint()
        self.end = QPoint()
        self.is_selecting = False
        # 结果态下拖动边/角调整选区用；松手立即重新识别翻译
        self._drag_mode = None          # 'move' / 'resize' / None
        self._resize_edges = frozenset()
        self._drag_origin = QPoint()
        self._drag_start_rect = QRect()
        # 全屏截图背景，初始化失败时保持为None，供后续判空
        self.full_screen = None
        # 冻结整屏的位图（抓拍失败时为None）；遮罩全程画它，不再透出实时桌面
        self._frozen_pixmap = None

        # 覆盖范围与坐标基准：默认整个虚拟桌面（所有显示器，副屏在主屏左侧/
        # 上方时桌面原点为负）。先给出兜底值：即使探测抛异常也不会因缺属性报错
        self.screen_width = 0
        self.screen_height = 0
        self._grab_scale = 1.0
        self._grab_scale_y = 1.0
        # 混合 DPI 校准产物：局部逻辑 (0,0) 的物理屏幕坐标、物理/逻辑倍率、
        # 以及局部逻辑 → 抓拍图像素的仿射映射 (ox, oy, kx, ky)
        self._mixed_dpr = False
        self._local_to_img = None
        self._local_phys_origin = None
        self._local_phys_scale = None
        self._phys_monitors_cache = []
        self._mixed_calibrated_shown = False
        self._desktop_rect = QRect(0, 0, 0, 0)
        self._screen_rects = []
        self._cover_all_screens = False
        self._resolve_desktop()

        # 磁吸状态：启动时枚举一次可见窗口矩形，拖拽期间不重复枚举。
        from .window_enum import get_visible_window_rects
        self._snap_window_rects = self._window_rects_local(
            get_visible_window_rects())
        self._active_snap_lines = None  # 当前激活的参考线

        # 结果态：识别/翻译完成后就地覆盖展示
        self._result = None          # 最近一次成功的 payload
        self._result_rect = None     # 选区逻辑矩形（结果态绘制用）
        self._crop_pixmap = None     # 选区冻结背景，带 devicePixelRatio 供遮罩绘制
        self._scale = 1.0            # 逻辑坐标 → 图像物理像素的横向倍率
        self._scale_y = 1.0          # 纵向倍率（DPI 缩放信息缺失时可与横向不同）
        self._blocks = []            # 逻辑坐标行块
        self._paragraphs = []        # [(屏幕矩形, [块下标]), ...]
        self._hover_paragraph = None  # 悬停命中的段落下标
        self._pinned_paragraph = None  # 单击钉住的段落下标
        self._mode = result_render.MODE_TRANSLATED
        self._loading = False
        self._error = None
        # 失败态的呈现：标题与诊断信息单独存，卡片不再把标题重复写成正文
        self._error_title = '处理失败'
        self._diagnosis = ''
        # 失败态兜底动作要用的现场：选区原图与已识别出的原文
        self._pending_image = None
        self._pending_region = None
        self._pending_text = ''
        self._failure_toolbar = None
        # 加载阶段：ocr（识别中）/ translate（翻译中），画在转圈下方
        self._loading_stage = 'ocr'
        # 加载动画：角度由定时器推进，只重绘胶囊那一小块
        self._spinner_angle = 0
        self._spinner_timer = None
        self._spinner_rect = None
        self._toolbar = None
        # 每次确认选区递增，用于丢弃上一次选区的迟到结果
        self._request_id = 0

        try:
            # 遮罩铺满整个桌面：跨屏窗口不能用 showFullScreen（它只会占住一块屏），
            # 所以几何在这里定好，显示由调用方 show()
            self.setGeometry(self._desktop_rect)

            # 截取桌面作为背景。
            # 这里不能传 bbox：Pillow 的 bbox 是“屏幕坐标”，传入后会被减去
            # 虚拟桌面原点（all_screens=True 时原点是 SM_XVIRTUALSCREEN，副屏在
            # 主屏左侧时是负数），bbox=(0,0,宽,高) 会裁到主屏内容再补黑边。
            # all_screens=True 不传 bbox 得到的就是整张虚拟桌面，与覆盖范围一致。
            self.full_screen = (ImageGrab.grab(all_screens=self._cover_all_screens)
                                if grab_desktop else None)
            # 高分屏下 ImageGrab 拿到的是物理像素，记下横纵倍率供裁剪换算
            if self.full_screen and self.screen_width:
                self._grab_scale = self.full_screen.width / self.screen_width
                scale_y = self.full_screen.height / max(1, self.screen_height)
                self._grab_scale_y = scale_y
                if abs(scale_y - self._grab_scale) > 0.02:
                    # 横纵倍率对不上：抓拍范围与遮罩范围不一致，裁剪框会整体偏移，
                    # 记下来便于排查（不中断截图）
                    logger.warning(f"抓拍倍率横纵不一致（{self._grab_scale:.3f} / "
                                   f"{scale_y:.3f}），截图坐标可能偏移："
                                   f"图 {self.full_screen.size}，"
                                   f"桌面 {self.screen_width}x{self.screen_height}")
            if self._mixed_dpr and self.full_screen is not None:
                # 混合 DPI 初次校准（showEvent 里显示后再复核一次）
                self._calibrate_mixed_dpr()
            # 冻结整屏：遮罩显示期间一直画这张抓拍图。透明窗口若靠“挖空选区”
            # 露出实时桌面，选区里自刷新的内容（视频、时钟、进度条）会继续动，
            # 用户框到的画面与最终识别到的画面也可能不是同一帧。
            self._frozen_pixmap = result_render.pil_to_qpixmap(
                self.full_screen, dpr=self._grab_scale) if self.full_screen else None

            # 设置光标
            self.setCursor(QCursor(Qt.CrossCursor))

            logger.info(f"截图窗口初始化，大小: {self.screen_width}x{self.screen_height}"
                        f"（桌面原点 {self._desktop_rect.x()},{self._desktop_rect.y()}，"
                        f"抓拍倍率 {self._grab_scale:.3f}，"
                        f"冻结整屏: {'成功' if self._frozen_pixmap else '失败'}）")
            if preset is not None:
                # 等窗口显示、事件循环转起来再落选区：工具条需要可见的宿主
                QTimer.singleShot(0, lambda: self._apply_preset(preset))
        except Exception:
            logger.exception("初始化截图窗口失败")

    # ---- [Capture] 配置读取 ----

    def capture_option(self, option, fallback=''):
        """读取 [Capture] 段字符串配置；配置缺失/异常时返回 fallback"""
        try:
            if self.config_manager is None:
                return fallback
            return self.config_manager.get_capture_option(
                option, fallback=str(fallback))
        except Exception:
            return fallback

    def capture_option_int(self, option, default, lo, hi):
        """读取 [Capture] 段整数配置并夹到合法范围"""
        try:
            value = int(str(self.capture_option(option, default)).strip())
            return max(lo, min(hi, value))
        except Exception:
            return default

    def capture_option_bool(self, option, default=False):
        """读取 [Capture] 段布尔配置"""
        raw = str(self.capture_option(option, 'true' if default else 'false'))
        return raw.strip().lower() in ('true', '1', 'yes', 'on')

    def _apply_preset(self, preset):
        """
        套用预设选区并直接确认（跳过拖拽框选）

        Args:
            preset: 'fullscreen' / ('window', (l,t,r,b) 物理像素) / QRect
        """
        rect = None
        try:
            if isinstance(preset, str) and preset == 'fullscreen':
                rect = QRect(0, 0, self.screen_width, self.screen_height)
            elif isinstance(preset, tuple) and len(preset) == 2 \
                    and preset[0] == 'window':
                local = self._window_rects_local([preset[1]])
                if local:
                    l, t, r, b = local[0]
                    rect = QRect(l, t, max(1, r - l), max(1, b - t))
            elif isinstance(preset, QRect):
                rect = QRect(preset)
        except Exception:
            logger.exception("套用预设选区失败")
            rect = None

        if rect is None or rect.isEmpty():
            logger.warning("预设选区无效，退回交互框选")
            return
        # 夹进桌面范围，避免窗口在屏幕外时裁出空图
        rect = rect.intersected(QRect(0, 0, self.screen_width,
                                      self.screen_height))
        if rect.width() <= self._MIN_SELECT_EDGE \
                or rect.height() <= self._MIN_SELECT_EDGE:
            return
        self.begin = QPoint(rect.left(), rect.top())
        self.end = QPoint(rect.left() + rect.width(),
                          rect.top() + rect.height())
        logger.info(f"套用预设选区 {rect.width()}x{rect.height()}")
        self._confirm_selection()

    @staticmethod
    def _read_int_config(config_manager, option, default, lo, hi):
        """
        从 [Overlay] 段读取整数配置并夹取到合法范围

        Args:
            config_manager: 配置管理器实例（可为None）
            option (str): 配置项名
            default (int): 读取失败/未设置时的默认值
            lo (int): 最小值
            hi (int): 最大值

        Returns:
            int: 夹取后的配置值
        """
        try:
            raw = config_manager.get_overlay_option(option, fallback=str(default))
            value = int(str(raw).strip())
            return max(lo, min(hi, value))
        except Exception:
            return default

    def _resolve_desktop(self):
        """
        确定遮罩覆盖的桌面范围与各显示器在局部坐标里的位置

        局部坐标 = 虚拟桌面坐标 - 桌面原点：副屏在主屏左侧/上方时桌面原点为负，
        遮罩自己的坐标系从这个原点开始，Win32 拿到的矩形要减去它才能对上。
        """
        try:
            bounds = desktop_bounds()
            if bounds is not None:
                self._desktop_rect, self._cover_all_screens = bounds
            self._mixed_dpr = _is_mixed_dpr()
            if self._mixed_dpr:
                self._cover_all_screens = True
                self._phys_monitors_cache = _win32_physical_monitors()
            self._screen_rects = [
                QRect(s.geometry()).translated(-self._desktop_rect.x(),
                                                -self._desktop_rect.y())
                for s in QApplication.screens()]
        except Exception as e:
            logger.warning(f"确定桌面范围失败: {e}")

        if self._desktop_rect.isEmpty():
            # 探测失败：退回过时的 desktop()，至少保证遮罩有正确的尺寸
            try:
                screen = QApplication.desktop()
                self._desktop_rect = QRect(0, 0, screen.width(), screen.height())
            except Exception as e:
                logger.warning(f"取桌面尺寸失败: {e}")
        if not self._screen_rects:
            self._screen_rects = [QRect(0, 0, self._desktop_rect.width(),
                                        self._desktop_rect.height())]

        self.screen_width = self._desktop_rect.width()
        self.screen_height = self._desktop_rect.height()

    def covers_multiple_screens(self):
        """
        遮罩是否覆盖了多块显示器

        跨屏窗口只能用 show()：showFullScreen() 会把窗口铺满它所在的那一块屏，
        等于把另一块屏重新露出来（又会开始刷新）。

        Returns:
            bool: 覆盖的显示器是否多于一块
        """
        return len(self._screen_rects) > 1

    # 遮罩主题色（与 managers/styles.py 的深色蓝主题一致）
    _ACCENT = QColor("#3b82f6")               # 强调蓝：选区边框
    _BUBBLE_BG = QColor(30, 36, 48, 235)      # 气泡底：主题面板色
    _BUBBLE_TEXT = QColor("#93c5fd")          # 气泡文字：淡蓝

    # 加载动画：选区居中的小圆环。只转圈、不带文字——等待本身不需要解释
    _SPINNER_BOX = 44                         # 胶囊直径（像素）
    _SPINNER_RING_INSET = 11                  # 圆环距胶囊边缘的留白
    _SPINNER_WIDTH = 2.5                      # 圆环线宽
    _SPINNER_ARC = 280                        # 弧长（度）：留缺口才看得出在转
    _SPINNER_STEP = 20                        # 每帧转过的角度
    _SPINNER_INTERVAL = 33                    # 帧间隔（毫秒，约 30fps）

    # 默认可调参数（实际值从 [Overlay] 配置段读取）
    _DEFAULT_DIM_OPACITY = 90                 # 暗角透明度 (0~180)
    _DEFAULT_SNAP_THRESHOLD = 12              # 磁吸阈值（像素）

    # 小于该宽/高的选区视为误触（单击或抖动）
    _MIN_SELECT_EDGE = 10
    # 结果态拖动时边/角的命中范围（像素）
    _HANDLE_HIT = 10
    # 角标悬停动画：命中半径、帧间隔、每帧进度（约 100 ms 走完）
    _MARK_HOVER_HIT = 16
    _MARK_FRAME_MS = 16
    _MARK_STEP = 0.16

    def paintEvent(self, event):
        """
        绘制事件：柔和暗角 + 蓝色发光选区 + 角标记 + 尺寸气泡，
        结果态改为就地覆盖译文 + 工具条 + 气泡卡片
        """
        try:
            painter = QPainter(self)
        except Exception as e:
            # 连画布都建不出来：留着空帧比抛出去好（异常会终止整个进程）
            logger.error(f"遮罩创建画布失败: {e}")
            return
        if not painter.isActive():
            logger.error("遮罩画布未能创建，本帧跳过绘制")
            return
        try:
            self._paint(painter)
            if self._capture_toast:
                self._draw_pill(
                    painter, self._result_rect or self.rect(),
                    self._capture_toast)
        except Exception as e:
            # paintEvent 里抛异常等于把进程带走（Qt 不接 Python 异常，也不打印栈）
            logger.exception(f"遮罩绘制失败: {e}")
        finally:
            painter.end()

    def _paint(self, painter):
        """遮罩一帧的实际绘制内容（异常由 paintEvent 兜住）"""
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 柔和暗角（未选择时也铺一层，提示处于截图模式）
        dim_color = QColor(0, 0, 0, self._dim_opacity)

        result_state = (self._loading or self._error or self._result is not None) \
            and not self.is_selecting
        selecting_state = self.is_selecting and not result_state
        rect = None
        if selecting_state:
            # 磁吸：拖拽中实时计算吸附结果（显示/裁剪用吸附后矩形）
            snapped, guides = self._snap_rect(self._get_rect())
            self._active_snap_lines = guides if guides else None
            rect = snapped

        bright = self._result_rect if result_state else rect
        if bright is not None and not bright.isEmpty() \
                and self._frozen_pixmap is not None:
            # 有明确亮出区域时：只画选区外的 4 块底图+暗角，选区内部不再提前铺一遍
            # （结果态由 _draw_result 的不透明底图覆盖，框选态下面单画一次选区）。
            # 相比「整屏亮图 + 整屏暗角 + 再重画选区」每次移动少处理一遍全屏像素。
            self._draw_dimmed_exterior(painter, bright, dim_color)
        else:
            # 未框选时底层先铺冻结的整屏抓拍：遮罩必须是一张静止画面，否则背后
            # 自刷新的内容会继续动（“界面没锁住”）。
            self._draw_frozen_screen(painter)
            painter.fillRect(self.rect(), dim_color)

        # 框选拖拽中画选区（此时还没有结果可展示）
        if result_state:
            self._draw_result(painter)
            return

        if not self.is_selecting:
            self._draw_hint(painter)
            if not self._capture_edit:
                # 翻译模式同样支持窗口悬停高亮与单击选窗（OCR 高频用法）
                self._draw_window_hover(painter)
            if self.capture_only and not self._capture_edit:
                self._draw_capture_magnifier(painter)
            return

        # 1) 亮出选区：从同一张冻结图里按选区重绘（100%亮度，无窗口级压暗）。
        #    这里不能再用 CompositionMode_Clear 挖空——挖空露出的是实时桌面，
        #    等于把冻结的整屏又开了一个“会动的窗口”。
        self._draw_frozen_region(painter, rect)

        # 2) 绘制装饰
        painter.setBrush(Qt.NoBrush)

        # 3) 外发光：宽而淡的蓝色描边
        glow = QColor(self._ACCENT)
        glow.setAlpha(55)
        painter.setPen(QPen(glow, 6))
        painter.drawRect(rect.adjusted(-2, -2, 2, 2))

        # 4) 主边框：2px 强调蓝
        painter.setPen(QPen(self._ACCENT, 2))
        painter.drawRect(rect)

        # 5) 四角白色标记（snipaste 风格，帮助确认选区边界）
        self._draw_corner_marks(painter, rect)

        # 6) 磁吸参考线（吸附到窗口/屏幕边缘时显示）
        self._draw_snap_guides(painter, rect)

        # 7) 尺寸气泡
        self._draw_size_bubble(painter, rect)

        # 8) 放大镜（纯截图）：跟随光标，取色与精确对齐用
        if self.capture_only:
            self._draw_capture_magnifier(painter)

    def _draw_frozen_screen(self, painter):
        """把冻结的整屏抓拍铺满遮罩（抓拍缺失时留空，退回透出实时桌面）"""
        if self._frozen_pixmap is None:
            return
        if getattr(self, '_local_to_img', None) is not None:
            self._draw_frozen_region(painter, self.rect())
            return
        if abs(self._grab_scale_y - self._grab_scale) < 0.001:
            # 位图带 devicePixelRatio，按逻辑坐标 1:1 贴回，不做重采样
            painter.drawPixmap(0, 0, self._frozen_pixmap)
        else:
            # 横纵倍率不一致时 1:1 贴回会超出（或不足）遮罩高度，按遮罩缩放
            painter.drawPixmap(self.rect(), self._frozen_pixmap)

    def _draw_dimmed_exterior(self, painter, bright_rect, dim_color):
        """只把选区外的四块区域铺上冻结底图并压暗（像素互不重叠、不留缝）"""
        for part in exterior_rects(self.rect(), bright_rect):
            self._draw_frozen_region(painter, part)
            painter.fillRect(part, dim_color)

    def _draw_frozen_region(self, painter, rect):
        """
        按选区裁剪重绘冻结图：选区保持原屏亮度，且与暗角是同一帧静止画面

        直接把目标矩形对应的源图像区域（sourceRect）交给 drawPixmap，不再把整张
        位图传进去靠 setClipRect 裁剪，软件光栅下只处理选区大小的像素。

        Args:
            painter (QPainter): 当前绘制器
            rect (QRect): 选区（逻辑坐标）
        """
        if self._frozen_pixmap is None:
            # 抓拍失败（ImageGrab 不可用）：只能退回挖空，至少能让用户看清选区
            painter.save()
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.fillRect(rect, Qt.transparent)
            painter.restore()
            return
        pm = self._frozen_pixmap
        # drawPixmap(target, pm, source) 的 source 以位图物理像素为单位（已实测）
        kx = pm.width() / max(1, self.width())
        ky = pm.height() / max(1, self.height())
        mapping = getattr(self, '_local_to_img', None)
        if mapping is not None:
            # 混合 DPI 校准后的局部坐标 → 物理虚拟屏图像像素线性映射
            ox, oy, mx, my = mapping
            source = QRectF(rect.left() * mx + ox, rect.top() * my + oy,
                            rect.width() * mx, rect.height() * my)
        else:
            source = QRectF(rect.left() * kx, rect.top() * ky,
                            rect.width() * kx, rect.height() * ky)
        painter.drawPixmap(QRectF(rect), pm, source)

    def _draw_hint(self, painter):
        """未开始选择时的操作提示条（顶部居中）"""
        text = ("拖拽框选 · 单击选中窗口 · 右键或ESC取消"
                if self.capture_only
                else "拖拽选择要翻译的区域 · 右键或ESC取消")
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        area = self._hint_area()
        tw = metrics.boundingRect(text).width() + 28
        th = metrics.height() + 10
        bx = area.center().x() - tw // 2
        by = area.top() + max(int(area.height() * 0.06), 12)
        bubble = QRect(bx, by, tw, th)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._BUBBLE_BG)
        painter.drawRoundedRect(bubble, th // 2, th // 2)
        painter.setPen(QPen(self._BUBBLE_TEXT))
        painter.drawText(bubble, Qt.AlignCenter, text)

    def _hint_area(self):
        """
        操作提示条所在的那一块显示器

        多屏时居中在整个桌面会让气泡跨在屏幕接缝上，放在鼠标当前所在的那块屏
        更自然。

        Returns:
            QRect: 鼠标所在显示器的遮罩局部矩形（找不到时用整个桌面）
        """
        pos = QCursor.pos() - self._desktop_rect.topLeft()
        for rect in self._screen_rects:
            if rect.contains(pos):
                return rect
        return QRect(0, 0, self.screen_width, self.screen_height)

    def _draw_corner_marks(self, painter, rect):
        """选区四角的白色 L 形标记；鼠标靠近的角放大并转蓝（悬停动画）"""
        length = 14
        corners = (
            (rect.left(), rect.top(), 1, 1),
            (rect.right(), rect.top(), -1, 1),
            (rect.left(), rect.bottom(), 1, -1),
            (rect.right(), rect.bottom(), -1, -1),
        )
        for index, (x, y, dx, dy) in enumerate(corners):
            grow = (self._hover_mark_progress
                    if index == self._hover_mark else 0.0)
            if grow:
                color = QColor(96, 165, 250)
                color.setAlpha(min(255, int(170 + 85 * grow)))
            else:
                color = QColor(255, 255, 255, 220)
            painter.setPen(QPen(color, 2 + 1.2 * grow))
            arm = length * (1 + 0.5 * grow)
            painter.drawLine(x, y, int(x + dx * arm), y)
            painter.drawLine(x, y, x, int(y + dy * arm))

    def _draw_handles(self, painter, rect, hot_edges=None):
        """
        结果态的可拖拽手柄：鼠标靠近的那个放大发亮（悬停动画）

        Args:
            painter: 当前绘制器
            rect (QRect): 选区矩形
            hot_edges (frozenset 或 None): 正在拖动的边；这些边上的手柄直接
                满进度放大，不必等悬停动画走完
        """
        size = 7.0
        for index, point in enumerate(self._mark_points(rect, 'handle')):
            grow = (self._hover_mark_progress
                    if index == self._hover_mark else 0.0)
            if hot_edges and self._handle_edges(index) & hot_edges:
                grow = 1.0
            side = size + 4.0 * grow
            half = side / 2.0
            painter.setPen(
                QPen(QColor(255, 255, 255, min(255, int(230 + 25 * grow))),
                     1 + grow))
            fill = QColor(self._ACCENT)
            if grow:
                fill = fill.lighter(int(100 + 30 * grow))
            painter.setBrush(fill)
            painter.drawRect(
                QRectF(point.x() - half, point.y() - half, side, side))
        painter.setBrush(Qt.NoBrush)

    @staticmethod
    def _handle_edges(index):
        """八向手柄下标 → 它所在的边集合（与 _mark_points 的顺序对应）"""
        return _HANDLE_EDGE_MAP[index]

    # ---- 角标悬停动画 ----

    def _mark_target(self):
        """
        当前该渲染哪种角标

        Returns:
            tuple[QRect 或 None, str 或 None]: (选区矩形, 'corner'/'handle')
        """
        if self.is_selecting:
            rect, _guides = self._snap_rect(self._get_rect())
            return rect, 'corner'
        if self._result is not None or self._error:
            return self._result_rect, 'handle'
        return None, None

    @staticmethod
    def _mark_points(rect, kind):
        """角标位置：选区四角（corner）或八向手柄（handle）"""
        if kind == 'corner':
            return [rect.topLeft(), rect.topRight(),
                    rect.bottomLeft(), rect.bottomRight()]
        cx = rect.center().x()
        cy = rect.center().y()
        return [rect.topLeft(), rect.topRight(),
                rect.bottomLeft(), rect.bottomRight(),
                QPoint(cx, rect.top()), QPoint(cx, rect.bottom()),
                QPoint(rect.left(), cy), QPoint(rect.right(), cy)]

    def _update_mark_hover(self, pos):
        """鼠标靠近角标/边线 → 启动放大与高亮动画；离开 → 复原"""
        rect, kind = self._mark_target()
        index = None
        edges = frozenset()
        if rect is not None and not rect.isEmpty():
            for i, point in enumerate(self._mark_points(rect, kind)):
                if abs(point.x() - pos.x()) <= self._MARK_HOVER_HIT \
                        and abs(point.y() - pos.y()) <= self._MARK_HOVER_HIT:
                    index = i
                    break
            if kind == 'handle':
                # 边线与手柄用同一套命中规则（_hit_zone），保证「看着亮的地方
                # 一定抓得住」，不会亮了一条边却拖不动
                zone = self._hit_zone(pos, rect)
                if zone is not None and zone[0] == 'resize':
                    edges = zone[1]
        if index == self._hover_mark and edges == self._hover_edges:
            return
        self._hover_mark = index
        self._hover_edges = edges
        self._start_mark_anim()

    def _clear_hover(self):
        """收掉全部悬浮反馈（鼠标移出遮罩、进入拖动时用）"""
        if self._hover_mark is None and not self._hover_edges:
            return
        self._hover_mark = None
        self._hover_edges = frozenset()
        self._start_mark_anim()

    def showEvent(self, event):
        """窗口真正显示时刷新初始防误触起点并确保拿到键盘焦点"""
        super().showEvent(event)
        if not getattr(self, '_shown_once', False):
            self._shown_once = True
            self._opened_ts = time.monotonic()
        if self._mixed_dpr and not self._mixed_calibrated_shown:
            self._mixed_calibrated_shown = True
            self._calibrate_mixed_dpr()
        if not getattr(self, '_dpi_notice_shown', False):
            self._dpi_notice_shown = True
            if self._mixed_dpr and not self._local_to_img:
                self._show_capture_toast(
                    '混合缩放多屏坐标校准失败，跨屏选区坐标可能偏差',
                    duration_ms=3500)
        self.setFocus()

    def leaveEvent(self, event):
        """鼠标移出遮罩：边线/手柄的悬浮高亮要收掉，不能留一条亮着的边"""
        self._clear_hover()
        super().leaveEvent(event)

    def _start_mark_anim(self):
        """每帧推进一点悬停进度，走完即停表（静止时零开销）"""
        if self._hover_timer is None:
            self._hover_timer = QTimer(self)
            self._hover_timer.setInterval(self._MARK_FRAME_MS)
            self._hover_timer.timeout.connect(self._tick_mark_anim)
        if not self._hover_timer.isActive():
            self._hover_timer.start()

    def _tick_mark_anim(self):
        """手柄放大与边线高亮两条进度一起推进，都到位才停表"""
        settled = True
        for attr, active in (('_hover_mark_progress', self._hover_mark is not None),
                             ('_edge_progress', bool(self._hover_edges))):
            target = 1.0 if active else 0.0
            current = getattr(self, attr)
            delta = target - current
            if abs(delta) <= self._MARK_STEP:
                setattr(self, attr, target)
            else:
                setattr(self, attr,
                        current + (self._MARK_STEP if delta > 0
                                   else -self._MARK_STEP))
                settled = False
        if settled and self._hover_timer is not None:
            self._hover_timer.stop()
        self.update()

    def _draw_snap_guides(self, painter, rect):
        """吸附激活时绘制蓝色虚线参考线，提示当前吸附目标"""
        guides = getattr(self, '_active_snap_lines', None)
        if not guides:
            return
        pen = QPen(QColor("#60a5fa"), 1, Qt.DashLine)
        painter.setPen(pen)
        for kind, pos in guides:
            if kind in ('x', 'x2'):
                painter.drawLine(pos, 0, pos, self.screen_height)
            else:
                painter.drawLine(0, pos, self.screen_width, pos)

    def _calibrate_mixed_dpr(self):
        """
        混合 DPI 下把遮罩窗口按物理像素铺满虚拟桌面，并建立局部逻辑 ↔ 物理像素映射

        Qt 逻辑全局坐标在不同 DPR 屏幕之间由各自倍率折算，单一 _grab_scale 无法
        换算到整幅物理抓拍图；但一个 HWND 客户区到屏幕物理坐标的映射是线性的：
        - ClientToScreen(0,0) 给出局部逻辑 (0,0) 对应的屏幕物理坐标；
        - GetClientRect 物理宽 / widget.width() 给出 Qt 实际采用的横纵缩放因子；
        - SetWindowPos 直接按物理像素把窗口精确摆到虚拟屏矩形（同步触发 Qt 的
          WM_MOVE/WM_SIZE 更新 width/height），随后重测一次消除舍入误差。
        返回是否校准成功。
        """
        if sys.platform != 'win32':
            return False
        try:
            import ctypes
            from ctypes import wintypes

            class POINT(ctypes.Structure):
                _fields_ = [('x', wintypes.LONG), ('y', wintypes.LONG)]

            class RECT(ctypes.Structure):
                _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                            ('right', wintypes.LONG), ('bottom', wintypes.LONG)]

            user32 = ctypes.windll.user32
            hwnd = int(self.winId())
            if not hwnd:
                return False

            def measure():
                rc = RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rc))
                pt = POINT(0, 0)
                user32.ClientToScreen(hwnd, ctypes.byref(pt))
                cw, ch = rc.right - rc.left, rc.bottom - rc.top
                return (float(pt.x), float(pt.y), cw, ch,
                        (cw / max(1, self.width())) if cw > 0 else 1.0,
                        (ch / max(1, self.height())) if ch > 0 else 1.0)

            vx, vy, vw, vh = _virtual_screen_metrics()
            if vw <= 0 or vh <= 0:
                mons0 = self._phys_monitors_cache or _win32_physical_monitors()
                if mons0:
                    vx = min(m['rect'][0] for m in mons0)
                    vy = min(m['rect'][1] for m in mons0)
                    vw = max(m['rect'][2] for m in mons0) - vx
                    vh = max(m['rect'][3] for m in mons0) - vy
            if vw > 0 and vh > 0:
                user32.SetWindowPos(
                    wintypes.HWND(hwnd), None, int(vx), int(vy), int(vw), int(vh),
                    0x0004 | 0x0010 | 0x0200)  # NOZORDER|NOACTIVATE|NOOWNERZORDER

            cx0, cy0, _cw, _ch, sx, sy = measure()
            self._local_phys_origin = (cx0, cy0)
            self._local_phys_scale = (sx, sy)
            self._desktop_rect = QRect(self.geometry())
            self.screen_width = self.width()
            self.screen_height = self.height()

            img_w = (self.full_screen.width if self.full_screen is not None
                     else int(round(vw)))
            img_h = (self.full_screen.height if self.full_screen is not None
                     else int(round(vh)))
            rx = img_w / max(1, vw) if vw > 0 else 1.0
            ry = img_h / max(1, vh) if vh > 0 else 1.0
            ox = (cx0 - vx) * rx
            oy = (cy0 - vy) * ry
            kx, ky = sx * rx, sy * ry
            self._local_to_img = (ox, oy, kx, ky)
            self._grab_scale = kx or 1.0
            self._grab_scale_y = ky or 1.0
            if self._frozen_pixmap is not None:
                self._frozen_pixmap.setDevicePixelRatio(self._grab_scale)

            mons = self._phys_monitors_cache or _win32_physical_monitors()
            self._phys_monitors_cache = mons
            if mons:
                local_rects = []
                for m in mons:
                    l, t, r, b = m['rect']
                    local_rects.append(QRect(
                        int(round((l - cx0) / sx)), int(round((t - cy0) / sy)),
                        max(1, int(round((r - l) / sx))),
                        max(1, int(round((b - t) / sy)))))
                self._screen_rects = local_rects
            logger.info(f"混合 DPI 校准完成：局部原点物理=({cx0:.1f},{cy0:.1f})，"
                        f"物理/逻辑倍率=({sx:.4f},{sy:.4f})，虚拟屏=({vx},{vy},{vw}x{vh})")
            self.update()
            return True
        except Exception:
            logger.exception("混合 DPI 校准失败")
            return False

    def local_rect_to_image_box(self, rect):
        """
        把遮罩局部逻辑矩形换算为 full_screen 图像的物理像素开区间裁剪框 (l, t, r, b)
        """
        image_w = self.full_screen.width if self.full_screen is not None else 0
        image_h = self.full_screen.height if self.full_screen is not None else 0
        mapping = getattr(self, '_local_to_img', None)
        if mapping is not None:
            ox, oy, mx, my = mapping
            l, t = rect.left() * mx + ox, rect.top() * my + oy
            r = (rect.left() + rect.width()) * mx + ox
            b = (rect.top() + rect.height()) * my + oy
        else:
            scale_x = self._grab_scale
            scale_y = self._grab_scale_y
            l, t = rect.left() * scale_x, rect.top() * scale_y
            r = (rect.left() + rect.width()) * scale_x
            b = (rect.top() + rect.height()) * scale_y
        return (
            max(0, min(image_w, int(round(l)))),
            max(0, min(image_h, int(round(t)))),
            max(0, min(image_w, int(round(r)))),
            max(0, min(image_h, int(round(b)))),
        )

    def _window_rects_local(self, rects):
        """
        把 Win32 窗口矩形换算成遮罩局部逻辑坐标

        GetWindowRect 给的是物理像素的虚拟桌面绝对坐标，而遮罩的选区、屏幕
        边界与吸附线全是 Qt 的逻辑坐标；混用的话高分屏下吸附线会整体偏掉
        (倍率-1) 倍，右边/下边的窗口边缘还会被 screen_width 判成"超出屏幕"
        而丢弃。先按抓取倍率换算，再减掉遮罩自身的逻辑原点。
        混合 DPI 校准时直接用实测的局部原点物理坐标与物理/逻辑倍率做线性换算。

        Args:
            rects (list[tuple[int, int, int, int]]): 物理像素的
                (left, top, right, bottom)

        Returns:
            list[tuple[int, int, int, int]]: 遮罩局部逻辑坐标矩形
        """
        origin_phys = getattr(self, '_local_phys_origin', None)
        scale_phys = getattr(self, '_local_phys_scale', None)
        if origin_phys is not None and scale_phys is not None:
            ox, oy = origin_phys
            sx, sy = scale_phys
            if sx and sy:
                return [
                    (int(round((l - ox) / sx)), int(round((t - oy) / sy)),
                     int(round((r - ox) / sx)), int(round((b - oy) / sy)))
                    for l, t, r, b in rects]
        scale_x = self._grab_scale or 1.0
        scale_y = self._grab_scale_y or 1.0
        origin_x, origin_y = self._desktop_rect.x(), self._desktop_rect.y()
        return [
            (int(round(l / scale_x)) - origin_x,
             int(round(t / scale_y)) - origin_y,
             int(round(r / scale_x)) - origin_x,
             int(round(b / scale_y)) - origin_y)
            for l, t, r, b in rects]

    def _snap_rect(self, rect):
        """
        磁吸：把选区四边吸附到附近窗口/屏幕边缘线（阈值内距离最小者优先）

        Args:
            rect (QRect): 原始选区

        Returns:
            tuple[QRect, list[tuple[str, int]]]: 吸附后选区与激活的参考线列表
        """
        # 收集候选边缘线：桌面外沿与每块显示器的边界 + 可见窗口四边
        # （垂直线与水平线分别归集）；多屏时接缝也是常用的对齐线
        xs = {0, self.screen_width}          # 垂直线
        ys = {0, self.screen_height}         # 水平线
        for screen_rect in self._screen_rects:
            xs.update((screen_rect.left(), screen_rect.right() + 1))
            ys.update((screen_rect.top(), screen_rect.bottom() + 1))
        for l, t, r, b in self._snap_window_rects:
            if l > 0:
                xs.add(l)
            if r < self.screen_width:
                xs.add(r)
            if t > 0:
                ys.add(t)
            if b < self.screen_height:
                ys.add(b)

        threshold = self._snap_threshold
        new_rect = QRect(rect)
        x_guides = []
        y_guides = []

        def _nearest(coord, lines):
            """返回阈值内最近的线位置，无则None"""
            best, best_d = None, threshold + 1
            for line in lines:
                d = abs(coord - line)
                if d < best_d:
                    best, best_d = line, d
            return best

        # 横向：左右一起吸再校验。窄选区两边可能吸到同一条线，塌成 0 宽的
        # 选区还不如不吸（用户在拖拽中会看到选区凭空消失）
        left_target = _nearest(rect.left(), xs)
        right_target = _nearest(rect.right() + 1, xs)
        candidate = QRect(rect)
        if left_target is not None:
            candidate.moveLeft(left_target)
        if right_target is not None:
            candidate.moveRight(right_target - 1)
        if candidate.width() > 0:
            new_rect = candidate
            if left_target is not None:
                x_guides.append(('x', left_target))
            if right_target is not None:
                x_guides.append(('x2', right_target))

        # 纵向同理
        top_target = _nearest(rect.top(), ys)
        bottom_target = _nearest(rect.bottom() + 1, ys)
        candidate = QRect(new_rect)
        if top_target is not None:
            candidate.moveTop(top_target)
        if bottom_target is not None:
            candidate.moveBottom(bottom_target - 1)
        if candidate.height() > 0:
            new_rect = candidate
            if top_target is not None:
                y_guides.append(('y', top_target))
            if bottom_target is not None:
                y_guides.append(('y2', bottom_target))

        return new_rect, x_guides + y_guides

    def _draw_size_bubble(self, painter, rect, hint=''):
        """
        尺寸提示气泡：优先放在选区上方居中，空间不足自动翻转到下方，
        并夹取在屏幕范围内不出界

        Args:
            painter (QPainter): 当前绘制器
            rect (QRect): 选区（逻辑坐标）
            hint (str): 追加在尺寸后面的操作提示（结果态拖动时用）
        """
        text = f"{rect.width()} × {rect.height()}"
        if hint:
            text = f"{text}   {hint}"
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        tw = metrics.boundingRect(text).width() + 20
        th = metrics.height() + 8

        bx = rect.center().x() - tw // 2
        by = rect.top() - th - 8
        if by < 4:
            # 上方空间不足：翻转到选区下方
            by = rect.bottom() + 8
        if by + th > self.screen_height - 4:
            by = self.screen_height - 4 - th
        bx = max(4, min(bx, self.screen_width - tw - 4))
        bubble = QRect(bx, by, tw, th)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._BUBBLE_BG)
        painter.drawRoundedRect(bubble, 6, 6)
        painter.setPen(QPen(self._BUBBLE_TEXT))
        painter.drawText(bubble, Qt.AlignCenter, text)

    # ------------------------------------------------------------------
    # 结果态：就地译文覆盖 + 工具条 + 气泡卡片
    # ------------------------------------------------------------------

    def show_result(self, payload):
        """
        展示一次识别/翻译结果

        Args:
            payload (dict): 含 image/region/blocks/block_texts/original_text/
                translated_text/languages/target_lang 的结果字典
        """
        image = payload.get('image')
        region = QRect(payload['region'])
        if image is None or region.width() <= 0 or region.height() <= 0:
            # 没有底图就没法就地展示（取色、绘制范围都来自它）
            self.show_failure(payload.get('error') or '选区图像不可用')
            return
        scale = image.width / max(1, region.width())
        scale_y = image.height / max(1, region.height())

        self._result = payload
        self._error = None
        self._error_title = '处理失败'
        self._diagnosis = ''
        self._pending_text = ''
        self._loading = False
        self._stop_loading_spinner()
        if self._failure_toolbar is not None:
            self._failure_toolbar.hide()
        self._result_rect = region
        self._scale = scale
        self._scale_y = scale_y
        self._crop_pixmap = result_render.pil_to_qpixmap(image, dpr=scale)
        self._blocks = result_render.to_logical_blocks(
            payload.get('blocks') or [], scale, scale_y)
        self._paragraphs = self._build_paragraphs()
        self._hover_paragraph = None
        self._pinned_paragraph = None

        if self.capture_only:
            self._enter_capture_edit()
        else:
            self._ensure_toolbar(payload)
        self.setCursor(QCursor(Qt.ArrowCursor))
        self.update()
        if self.capture_only:
            # 仅截图路径进的是编辑态，不存在"行块/译文/展示模式"，
            # 写成 translated 会让日志与统计误以为翻译成功了
            logger.info("截图编辑态就绪（仅截图，不识别不翻译）")
        else:
            logger.info(f"遮罩结果已展示：{len(self._blocks)} 行块，"
                        f"{len(payload.get('block_texts') or [])} 行译文，"
                        f"模式 {self._mode}")

    def show_failure(self, message, diagnosis=None, original_text='',
                     title='处理失败'):
        """
        识别/翻译失败：保留选区，给出可重试的错误卡片与失败态操作条

        与旧实现的关键差别：失败时不再收起所有可操作控件。翻译挂了但识别
        成功时，用户仍然需要把原文拷走；网络抖动时也需要原图留底，这些动作
        由失败态操作条提供，按钮可点，不靠猜键盘。

        Args:
            message (str): 给用户看的失败原因（正文）
            diagnosis (str 或 None): 一行诊断信息（接口/是否降级/引擎）
            original_text (str): 已识别出的原文；为空表示没有可复制的原文
            title (str): 卡片标题；空结果等非错误场景可换成更贴切的标题
        """
        self._result = None
        self._loading = False
        self._stop_loading_spinner()
        self._error = message or '处理失败'
        self._error_title = title or '处理失败'
        self._diagnosis = (diagnosis or '').strip()
        if original_text:
            self._pending_text = original_text
        self._hide_toolbar()
        self._ensure_failure_toolbar()
        self._show_toolbar()
        self.update()
        logger.warning("选区处理失败: " + self._error
                       + (f"（{self._diagnosis}）" if self._diagnosis else ''))

    def has_result(self):
        """当前是否已有可重译的结果"""
        return self._result is not None

    def _ensure_failure_toolbar(self):
        """创建失败态操作条（复用同一实例），并按现场启用兜底动作"""
        if self._failure_toolbar is None:
            toolbar = FailureToolbar(self)
            toolbar.retry_clicked.connect(self.retry_requested.emit)
            toolbar.copy_text_clicked.connect(self._failure_copy_text)
            toolbar.copy_image_clicked.connect(self._failure_copy_image)
            toolbar.save_image_clicked.connect(self._failure_save_image)
            toolbar.close_clicked.connect(self._cancel_screenshot)
            self._failure_toolbar = toolbar
        self._failure_toolbar.set_capabilities(
            text=bool((self._pending_text or '').strip()),
            image=self._pending_image is not None)

    def _failure_pixmap(self):
        """失败态可导出的选区原图（没有选区图时返回 None）"""
        image = self._pending_image
        if image is None:
            return None
        pixmap = result_render.pil_to_qpixmap(image)
        if pixmap is not None and self._scale > 1.0:
            pixmap.setDevicePixelRatio(self._scale)
        return pixmap

    def _failure_copy_text(self):
        """失败态兜底：把已识别出的原文复制到剪贴板（不收起遮罩，方便接着重试）"""
        text = (self._pending_text or '').strip()
        if not text:
            return

        def done(ok):
            if ok:
                logger.info("失败态已复制原文到剪贴板")
                self._telemetry_count('copy_text')
            else:
                QTimer.singleShot(0, lambda: self._show_capture_toast(
                    '复制失败：剪贴板被占用，请重试'))

        clipboard.set_text_later(text, on_done=done)

    def _failure_copy_image(self):
        """失败态兜底：复制选区原图（不收起遮罩）"""
        pixmap = self._failure_pixmap()
        if pixmap is None:
            return

        def done(ok):
            if ok:
                logger.info("失败态已复制选区原图到剪贴板")
                self._telemetry_count('copy_image')
            else:
                QTimer.singleShot(0, lambda: self._show_capture_toast(
                    '复制失败：剪贴板被占用，请重试'))

        clipboard.set_pixmap_later(pixmap, on_done=done)

    def _failure_save_image(self):
        """失败态兜底：保存选区原图"""
        pixmap = self._failure_pixmap()
        if pixmap is None:
            return
        self._telemetry_count('save_image')
        self._save_pixmap(pixmap, prefix='截图原图', title='保存原图')

    def set_loading_stage(self, stage):
        """
        切换加载阶段文案（识别中 / 翻译中）

        Args:
            stage (str): 'ocr' 或 'translate'
        """
        stage = 'translate' if stage == 'translate' else 'ocr'
        if stage != self._loading_stage:
            self._loading_stage = stage
            if self._loading:
                self.update()

    def current_payload(self):
        """当前结果字典（无结果时 None）"""
        return self._result

    def current_request_id(self):
        """最近一次选区的序号，用于丢弃过期结果"""
        return self._request_id

    def current_target_lang(self):
        """工具条上选择的目标语言；尚未选定时返回 None 用全局配置"""
        if self._toolbar is not None:
            return self._toolbar.current_language()
        return None

    def set_result_busy(self, busy):
        """
        请求进行中：禁用工具条，并在选区中央转圈

        重译/重试与首次识别共用同一个动画：界面里不再出现"翻译中"这类文字，
        等待只用一个转圈表达。
        """
        if self._toolbar is not None:
            self._toolbar.set_busy(busy)
        if busy:
            self._error = None
            self._loading = True
            self._start_loading_spinner()
            self.update()
        else:
            self._stop_loading_spinner()

    def _build_paragraphs(self):
        """把逻辑坐标行块聚成段落，返回 [(屏幕矩形, [块下标]), ...]"""
        if not self._blocks:
            return []
        origin = self._result_rect.topLeft()
        paragraphs = []
        for indices in group_paragraphs(self._blocks):
            left = min(self._blocks[i].left for i in indices)
            top = min(self._blocks[i].top for i in indices)
            right = max(self._blocks[i].right for i in indices)
            bottom = max(self._blocks[i].bottom for i in indices)
            rect = QRect(int(left) + origin.x(), int(top) + origin.y(),
                         int(right - left), int(bottom - top))
            paragraphs.append((rect, indices))
        return paragraphs

    def _active_paragraph(self):
        """当前展示卡片的段落：钉住的优先，其次悬停"""
        if self._pinned_paragraph is not None:
            return self._pinned_paragraph
        return self._hover_paragraph

    def _paragraph_at(self, pos):
        """命中测试：返回包含该屏幕坐标的段落下标，无则 None"""
        for index, (rect, _indices) in enumerate(self._paragraphs):
            if rect.contains(pos):
                return index
        return None

    def _draw_result(self, painter):
        """结果态绘制：冻结的选区底图 + 就地译文 + 高亮 + 卡片"""
        rect = self._result_rect
        if rect is None:
            return
        if self._drag_mode in ('move', 'resize'):
            # 拖动调整中：只预览新的选区范围（底图取自同一张冻结图），
            # 松手后才按新范围重裁，避免旧内容被拉变形
            self._draw_frozen_region(painter, rect)
            if self._drag_mode == 'resize':
                # 抓着的边满进度高亮：拖动中不再有 hover 命中，
                # 不锁住的话高亮会在新位置上一闪一闪
                self._draw_border(painter, rect, edges=self._resize_edges,
                                  progress=1.0)
                self._draw_handles(painter, rect, hot_edges=self._resize_edges)
            else:
                self._draw_border(painter, rect)
                self._draw_handles(painter, rect)
            hint = ('· 松开鼠标重新取景'
                    if self.capture_only and self._capture_edit
                    else '· 松开鼠标重新识别')
            self._draw_size_bubble(painter, rect, hint=hint)
            return
        if self._crop_pixmap is not None:
            # 精确贴满选区逻辑矩形：外部暗化已只画到选区外沿，这里必须无缺口覆盖
            pm = self._crop_pixmap
            painter.drawPixmap(QRectF(rect), pm,
                               QRectF(0, 0, pm.width(), pm.height()))
        else:
            # 结果未回投（加载/失败）时亮出选区原图：同一张冻结画面，避免透出实时桌面
            self._draw_frozen_region(painter, rect)

        if self._loading:
            self._draw_border(painter, rect)
            self._draw_loading_spinner(painter, rect)
            self._draw_stage_caption(painter, rect)
            return
        if self._error:
            self._draw_border(painter, rect)
            self._draw_handles(painter, rect)
            anchor, title, body, footer = self._error_card()
            self._draw_card(painter, anchor, title, body, footer)
            return

        payload = self._result or {}
        texts = payload.get('block_texts') or []
        if texts and self._mode != result_render.MODE_ORIGINAL:
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            # 覆盖块可能比选区高（双语要留两行），裁到选区内不出界
            painter.save()
            painter.setClipRect(rect)
            result_render.paint_blocks(
                painter, payload.get('image'), self._blocks, texts,
                rect.topLeft(), self._mode, scale=self._scale,
                scale_y=self._scale_y)
            painter.restore()
        # 纯截图编辑态：把标注重放到冻结底图之上（选区局部坐标）
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setClipRect(rect)
            painter.translate(rect.topLeft())
            self._capture_editor.paint(painter)
            painter.restore()

        self._draw_border(painter, rect)
        self._draw_handles(painter, rect)

        active = self._active_paragraph()
        if active is not None:
            self._draw_paragraph_highlight(painter, active)
        info = self._card_info()
        if info:
            self._draw_card(painter, *info)
        # 编辑态开启吸管时也给放大镜与色值预览（画在最上层不被卡片压住）
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None \
                and self._capture_editor.eyedropper_mode:
            capture_magnifier.draw_magnifier(
                painter, self._cursor_pos, self.full_screen,
                self._grab_scale or 1.0, self.rect(),
                origin=self._physical_screen_origin())

    def _physical_screen_origin(self):
        """整张抓拍图左上角对应的屏幕物理像素坐标（虚拟屏原点，通常为 0 或负值）"""
        cached = getattr(self, '_physical_origin_cache', None)
        if cached is not None:
            return cached
        origin = (0, 0)
        try:
            import ctypes
            # SM_XVIRTUALSCREEN=76, SM_YVIRTUALSCREEN=77（物理像素，进程 DPI 感知下）
            user32 = ctypes.windll.user32
            if self._cover_all_screens:
                origin = (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77))
        except Exception:
            origin = (0, 0)
        self._physical_origin_cache = origin
        return origin

    def _draw_border(self, painter, rect, edges=None, progress=None):
        """
        选区强调色边框；鼠标悬浮（或正在拖动）的边加粗并提亮

        Args:
            painter: 当前绘制器
            rect (QRect): 选区矩形
            edges (frozenset 或 None): 要高亮的边集合；None 表示用悬浮命中的边
            progress (float 或 None): 高亮进度 0~1；None 表示用动画进度
        """
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(self._ACCENT, 2))
        painter.drawRect(rect)
        if edges is None:
            edges = self._hover_edges
        if progress is None:
            progress = self._edge_progress
        if not edges or progress <= 0.0:
            return
        # 高亮只画命中的那几条边：让「能抓的是这一条」一眼可见，
        # 而不是整圈一起变粗（那样看不出抓的是哪边）
        glow = QColor(96, 165, 250)
        glow.setAlpha(int(110 * progress))
        painter.setPen(QPen(glow, 6 + 2 * progress))
        for start, end in self._edge_lines(rect, edges):
            painter.drawLine(start, end)
        hot = QColor(147, 197, 253)
        hot.setAlpha(int(255 * progress))
        painter.setPen(QPen(hot, 3 + 1.5 * progress))
        for start, end in self._edge_lines(rect, edges):
            painter.drawLine(start, end)

    @staticmethod
    def _edge_lines(rect, edges):
        """边集合 → [(起点, 终点), ...]（'l'/'r'/'t'/'b'）"""
        left, top = rect.left(), rect.top()
        right, bottom = rect.right(), rect.bottom()
        lines = []
        if 'l' in edges:
            lines.append((QPoint(left, top), QPoint(left, bottom)))
        if 'r' in edges:
            lines.append((QPoint(right, top), QPoint(right, bottom)))
        if 't' in edges:
            lines.append((QPoint(left, top), QPoint(right, top)))
        if 'b' in edges:
            lines.append((QPoint(left, bottom), QPoint(right, bottom)))
        return lines

    def _draw_paragraph_highlight(self, painter, index):
        """悬停/选中段落的蓝色高亮"""
        if index >= len(self._paragraphs):
            return
        rect, _ = self._paragraphs[index]
        rect = rect.adjusted(-2, -2, 2, 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 122, 255, 46))
        painter.drawRoundedRect(rect, 3, 3)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#60a5fa"), 1, Qt.DashLine))
        painter.drawRect(rect)

    def _error_card(self):
        """
        失败态卡片内容

        标题与正文各司其职：标题说明"发生了什么类型的事"，正文给原因，
        诊断行给"为什么"（接口/引擎/是否降级），脚注给键盘出口。
        旧实现把标题写成"识别失败"、正文又写一遍"识别失败：网络不可用"，
        同一句话读两遍，还挤掉了诊断信息的位置。
        """
        body = str(self._error)
        if self._diagnosis:
            body = f"{body}\n{self._diagnosis}"
        return (self._result_rect, self._error_title, body,
                'R 重试 · ESC 退出')

    def _card_info(self):
        """
        气泡卡片内容：命中段落时展示该段原文/译文，行级译文缺失时展示整段

        Returns:
            tuple 或 None: (anchor, title, body, footer)
        """
        payload = self._result
        if payload is None or self.capture_only:
            return None
        texts = payload.get('block_texts') or []
        title = self._card_title()

        index = self._active_paragraph()
        if index is not None and texts and index < len(self._paragraphs):
            rect, indices = self._paragraphs[index]
            original = '\n'.join(self._blocks[i].text for i in indices)
            translated = '\n'.join(texts[i] for i in indices if i < len(texts))
            return (rect, title, self._card_body(original, translated),
                    '单击取消选中 · Ctrl+C 复制该段')

        if texts:
            return None   # 就地覆盖已足够，不再压一张卡片

        body = self._card_body(payload.get('original_text', ''),
                              payload.get('translated_text', ''))
        return (self._result_rect, title, body,
                'Ctrl+C 复制 · T 切换模式 · P 钉住 · Ctrl+S 保存')

    def _card_title(self):
        """卡片标题：目标语言名"""
        if self._toolbar is not None:
            name = self._toolbar.current_language_text()
            if name:
                return f"译为 {name}"
        return result_render.MODE_LABELS.get(self._mode, '翻译结果')

    def _card_body(self, original, translated):
        """按当前模式组合卡片正文"""
        original = (original or '').strip()
        translated = (translated or '').strip()
        if self._mode == result_render.MODE_ORIGINAL:
            return original or translated
        if self._mode == result_render.MODE_BILINGUAL:
            return f"{original}\n{translated}".strip()
        return translated or original

    def _draw_card(self, painter, anchor, title, body, footer):
        """绘制结果卡片（自动定位到选区/工具条下方，越界翻转）"""
        width = min(result_render.CARD_MAX_WIDTH,
                    max(280, anchor.width() if anchor else 280))
        # 脚注被裁成半句等于没写：按脚注实际宽度把卡片撑开
        width = result_render.card_width_for_footer(painter, footer, width)
        size, lines = result_render.card_content_size(
            painter, body, title, footer, width)
        rect = result_render.card_geometry(
            self._card_anchor(anchor), self.rect(), size)
        rect = self._avoid_toolbar_overlap(rect)
        result_render.paint_card(painter, rect, title, lines, footer)

    def _visible_toolbar_rects(self):
        """当前所有可见浮层工具条的矩形（结果条/截图编辑条/失败操作条）"""
        rects = []
        for bar in (self._toolbar, self._capture_toolbar,
                    self._failure_toolbar):
            if bar is not None and not bar.isHidden():
                rects.append(QRect(bar.geometry()))
        return rects

    def _card_anchor(self, anchor):
        """卡片避开工具条：把选区下沿延伸到可见工具条底部"""
        rect = QRect(anchor)
        for bar_rect in self._visible_toolbar_rects():
            if bar_rect.bottom() > rect.bottom():
                rect.setBottom(bar_rect.bottom())
        return rect

    def _avoid_toolbar_overlap(self, rect):
        """确保卡片矩形不与任何可见工具条重叠（处理下方越界向上翻转的情形）"""
        rect = QRect(rect)
        for bar_rect in self._visible_toolbar_rects():
            if not rect.intersects(bar_rect):
                continue
            gap = result_render.CARD_GAP + 4
            below_y = bar_rect.bottom() + gap
            if below_y + rect.height() - 1 <= self.rect().bottom() - 2:
                rect.moveTop(below_y)
                continue
            above_y = bar_rect.top() - gap - rect.height() + 1
            if above_y >= self.rect().top() + 2:
                rect.moveTop(above_y)
                continue
            # 上下都放不下时挪到工具条右侧/左侧，最后兜底夹回屏幕内
            right_x = bar_rect.right() + 8
            if right_x + rect.width() <= self.rect().right() - 2:
                rect.moveLeft(right_x)
            else:
                rect.moveLeft(max(self.rect().left() + 4,
                                  bar_rect.left() - 8 - rect.width()))
            rect.moveTop(max(self.rect().top() + 4,
                             min(rect.top(), self.rect().bottom()
                                 - rect.height() - 2)))
        return rect

    def _draw_loading_spinner(self, painter, anchor):
        """
        选区居中的加载动画：一个深色小圆盘 + 旋转的弧

        比原来那句"识别并翻译中…"更安静，也省掉一行要看的中文；
        圆盘位置按选区中心算好并记下来，定时器只重绘这一小块，
        不必每帧把整张冻结桌面重画一遍。
        """
        size = self._SPINNER_BOX
        x = anchor.center().x() - size // 2
        y = anchor.center().y() - size // 2
        x = max(4, min(x, self.screen_width - size - 4))
        y = max(4, min(y, self.screen_height - size - 4))
        bubble = QRect(x, y, size, size)
        # 局部重绘范围：多留 2px 给抗锯齿边缘
        self._spinner_rect = bubble.adjusted(-2, -2, 2, 2)

        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._BUBBLE_BG)
            painter.drawRoundedRect(bubble, size // 2, size // 2)

            inset = self._SPINNER_RING_INSET
            ring = QRectF(bubble.adjusted(inset, inset, -inset, -inset))

            track = QColor(self._BUBBLE_TEXT)
            track.setAlpha(56)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(track, self._SPINNER_WIDTH))
            painter.drawEllipse(ring)

            arc = QPen(self._BUBBLE_TEXT, self._SPINNER_WIDTH)
            arc.setCapStyle(Qt.RoundCap)
            painter.setPen(arc)
            # Qt 的角度单位是 1/16 度；起点取负角度，视觉上是顺时针转
            painter.drawArc(
                ring, int(-self._spinner_angle * 16), int(-self._SPINNER_ARC * 16))
        finally:
            painter.restore()

    def _start_loading_spinner(self):
        """开始转圈（重复调用不会叠加定时器）"""
        if self._spinner_timer is None:
            self._spinner_timer = QTimer(self)
            self._spinner_timer.setInterval(self._SPINNER_INTERVAL)
            self._spinner_timer.timeout.connect(self._tick_loading_spinner)
        if not self._spinner_timer.isActive():
            self._spinner_angle = 0
            self._spinner_rect = None
            self._spinner_timer.start()

    def _tick_loading_spinner(self):
        """推进一帧：有上次的圆盘位置就只刷那一块"""
        self._spinner_angle = (self._spinner_angle + self._SPINNER_STEP) % 360
        rect = self._spinner_rect
        if rect is not None and not rect.isEmpty():
            self.update(rect)
        else:
            self.update()

    def _stop_loading_spinner(self):
        """停表：结果回来（成功或失败）后不再空转"""
        if self._spinner_timer is not None:
            self._spinner_timer.stop()
        self._spinner_rect = None

    def _draw_stage_caption(self, painter, anchor):
        """
        转圈下方的阶段说明（识别中… / 翻译中…）

        只加一行、字很小：等待本来就该安静，但"到底在等识别还是等翻译"
        决定了用户是继续等还是直接重试——P90 接近 3 秒时这一行很有用。
        """
        text = '翻译中…' if self._loading_stage == 'translate' else '识别中…'
        font = painter.font()
        font.setPointSize(9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.boundingRect(text).width() + 20
        height = metrics.height() + 8
        center_x = anchor.center().x()
        center_y = (anchor.center().y() + self._SPINNER_BOX // 2
                    + height // 2 + 6)
        x = max(4, min(center_x - width // 2, self.screen_width - width - 4))
        y = max(4, min(center_y - height // 2, self.screen_height - height - 4))
        bubble = QRect(x, y, width, height)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._BUBBLE_BG)
        painter.drawRoundedRect(bubble, height // 2, height // 2)
        painter.setPen(QPen(self._BUBBLE_TEXT))
        painter.drawText(bubble, Qt.AlignCenter, text)

    def _draw_pill(self, painter, anchor, text):
        """状态提示胶囊：贴在选区上/下沿外侧，不遮挡选区正中的内容"""
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        tw = metrics.boundingRect(text).width() + 26
        th = metrics.height() + 12
        area = self._local_screen_area(anchor)
        x = anchor.center().x() - tw // 2
        y = anchor.top() - th - 8
        if y < area.top() + 4:
            y = anchor.bottom() + 8
        if y + th > area.bottom() - 4:
            # 上下沿都放不下（例如选区贴满整屏）：退到底部角落，尽量不占中心
            y = max(area.top() + 4, area.bottom() - th - 8)
        x = max(area.left() + 4, min(x, area.right() - tw - 4))
        y = max(area.top() + 4, min(y, max(area.top() + 4, area.bottom() - th - 4)))
        bubble = QRect(x, y, tw, th)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._BUBBLE_BG)
        painter.drawRoundedRect(bubble, th // 2, th // 2)
        painter.setPen(QPen(self._BUBBLE_TEXT))
        painter.drawText(bubble, Qt.AlignCenter, text)

    def _local_screen_area(self, anchor):
        """anchor 所在显示器的可用区域（遮罩局部逻辑坐标，避开任务栏）"""
        origin_phys = getattr(self, '_local_phys_origin', None)
        scale_phys = getattr(self, '_local_phys_scale', None)
        if origin_phys is not None and scale_phys is not None \
                and self._phys_monitors_cache:
            # 混合 DPI：用物理显示器工作区（GetMonitorInfoW rcWork）换算局部坐标
            ox, oy = origin_phys
            sx, sy = scale_phys
            pcx = ox + anchor.center().x() * sx
            pcy = oy + anchor.center().y() * sy
            chosen = None
            for m in self._phys_monitors_cache:
                l, t, r, b = m['work']
                if l <= pcx < r and t <= pcy < b:
                    chosen = m
                    break
            if chosen is None:
                chosen = self._phys_monitors_cache[0]
            wl, wt, wr, wb = chosen['work']
            return QRect(
                int(round((wl - ox) / sx)), int(round((wt - oy) / sy)),
                max(1, int(round((wr - wl) / sx))),
                max(1, int(round((wb - wt) / sy))))
        try:
            global_point = anchor.center() + self._desktop_rect.topLeft()
            screen = QApplication.screenAt(global_point)
            if screen is not None:
                geo = screen.availableGeometry()
                origin = self._desktop_rect.topLeft()
                return geo.translated(-origin.x(), -origin.y())
        except Exception:
            pass
        return QRect(0, 0, self.screen_width, self.screen_height)

    # ---- 仅截图编辑态 ----
    # 编辑态编排（标注工具条 / 取字 / 滚动截图 / 输出 / 忙碌态兜底）已拆分到
    # managers/capture_session.py 的 CaptureSessionMixin，方法仍挂在本类上，行为不变。

    def _update_window_hover(self, pos):
        """命中包含光标的最小窗口矩形，供单击直接选中整个窗口"""
        self._window_hover_rect = None
        if self._capture_edit or self._result is not None \
                or self._loading or self._error:
            return
        best = None
        try:
            for l, t, r, b in self._snap_window_rects:
                rect = QRect(l, t, r - l, b - t)
                if rect.contains(pos) and (best is None or
                        rect.width() * rect.height()
                        < best.width() * best.height()):
                    best = rect
        except Exception:
            best = None
        self._window_hover_rect = best

    def _draw_window_hover(self, painter):
        rect = self._window_hover_rect
        if rect is None:
            return
        painter.setBrush(QColor(59, 130, 246, 38))
        painter.setPen(QPen(QColor(96, 165, 250, 220), 2))
        painter.drawRect(rect)
        self._draw_size_bubble(painter, rect, hint='· 单击选中窗口')

    def _draw_capture_magnifier(self, painter):
        if not self.capture_option_bool('magnifier', True):
            return
        capture_magnifier.draw_magnifier(
            painter, self._cursor_pos, self.full_screen,
            self._grab_scale or 1.0, self.rect(),
            origin=self._physical_screen_origin())

    def _ensure_toolbar(self, payload):
        """结果首次可用时创建工具条，之后复用同一实例"""
        if self._toolbar is not None:
            self._toolbar.set_busy(False)
            self._show_toolbar()
            return
        toolbar = OverlayToolbar(self, payload.get('languages') or [],
                                 current_lang=payload.get('target_lang'),
                                 mode=self._mode,
                                 capture_only=self.capture_only)
        toolbar.language_changed.connect(
            lambda lang: self.retranslate_requested.emit(lang, True))
        toolbar.mode_changed.connect(self._set_mode)
        toolbar.text_copy_clicked.connect(self._copy_text_kind)
        toolbar.image_save_clicked.connect(self._save_image)
        toolbar.image_copy_clicked.connect(self._copy_image)
        toolbar.pin_clicked.connect(self._pin_result)
        toolbar.close_clicked.connect(self._cancel_screenshot)
        self._toolbar = toolbar
        self._show_toolbar()

    def _show_toolbar(self):
        """显示并重新摆放工具条（翻译结果条 / 截图编辑条 / 失败操作条三选一）"""
        if self._error and not self.capture_only:
            toolbar = self._failure_toolbar
        else:
            toolbar = self._capture_toolbar if self.capture_only else self._toolbar
        if toolbar is None:
            return
        toolbar.adjustSize()
        available = max(120, self.screen_width - 8)
        width = toolbar.fit_width(available)
        height = toolbar.sizeHint().height()
        rect = self._result_rect or self.rect()

        area = self._local_screen_area(rect)
        x = rect.center().x() - width // 2
        x = max(area.left() + 4, min(x, max(area.left() + 4,
                                            area.right() - width - 4)))
        y = rect.bottom() + 8
        if y + height > area.bottom() - 4:
            y = rect.top() - height - 8
        y = max(area.top() + 4, min(y, max(area.top() + 4,
                                          area.bottom() - height - 4)))
        toolbar.setGeometry(x, y, width, height)
        toolbar.show()
        toolbar.raise_()

    def _hide_toolbar(self):
        """选择/加载态下收起工具条（保留实例与语言/工具选择）"""
        for toolbar in (self._toolbar, self._capture_toolbar,
                        self._failure_toolbar):
            if toolbar is not None:
                toolbar.hide()

    def _set_mode(self, mode):
        """切换三态展示并同步工具条选中态"""
        if mode not in result_render.MODES:
            return
        if mode != self._mode:
            self._telemetry_count('mode_switch')
        self._mode = mode
        if self._toolbar is not None:
            self._toolbar.set_mode(mode, emit=False)
        self.update()

    def _cycle_mode(self, direction=1):
        """T 键/滚轮：原文 → 双语 → 译文 循环（direction<0 反向）"""
        order = result_render.MODES
        index = order.index(self._mode) if self._mode in order else 0
        step = 1 if direction >= 0 else -1
        self._set_mode(order[(index + step) % len(order)])

    def _result_text(self):
        """
        当前应复制到剪贴板的文本

        选中/悬停某段时只复制该段，否则复制整段结果。
        """
        payload = self._result or {}
        texts = payload.get('block_texts') or []
        index = self._active_paragraph()
        if index is not None and texts and index < len(self._paragraphs):
            original = '\n'.join(self._blocks[i].text
                                 for i in self._paragraphs[index][1])
            translated = '\n'.join(texts[i] for i in self._paragraphs[index][1]
                                   if i < len(texts))
            return self._card_body(original, translated)
        return self._card_body(payload.get('original_text', ''),
                              payload.get('translated_text', ''))

    def _result_text_kind(self, kind):
        """
        取指定类型的文本：'original' 原文 / 'translated' 译文

        与 Ctrl+C 一致：选中/悬停某段时只取该段，否则取整段结果。

        Args:
            kind (str): 'original' 或 'translated'

        Returns:
            str: 可直接写入剪贴板的文本（可能为空）
        """
        payload = self._result or {}
        index = self._active_paragraph()
        if index is not None and index < len(self._paragraphs):
            indices = self._paragraphs[index][1]
            if kind == 'translated':
                texts = payload.get('block_texts') or []
                return '\n'.join(texts[i] for i in indices if i < len(texts))
            return '\n'.join(self._blocks[i].text for i in indices)
        if kind == 'translated':
            return (payload.get('translated_text') or '').strip()
        return (payload.get('original_text') or '').strip()

    def _copy_text_kind(self, kind):
        """工具条按钮：提取原文/译文文本到剪贴板"""
        text = self._result_text_kind(kind)
        if not text:
            return

        def done(ok):
            """确认写入生效才记日志并收起遮罩，失败在界面上给出可见提示"""
            if ok:
                label = '译文' if kind == 'translated' else '原文'
                logger.info(f"已复制{label}文本到剪贴板")
                self._telemetry_count('copy_text')
                QTimer.singleShot(0, self._finish_after_copy)
            else:
                QTimer.singleShot(0, lambda: self._show_capture_toast(
                    '复制失败：剪贴板被占用，请重试'))

        clipboard.set_text_later(text, on_done=done)

    def _copy_result(self):
        """
        复制当前展示文本到剪贴板（Ctrl+C）

        剪贴板被其他程序占用时写入会静默失败，故走带生效校验的重试写入；
        重试交给事件循环排（不在这Sleep），遮罩不会因为复制卡一下。
        """
        text = self._result_text()
        if not text:
            return

        def done(ok):
            """确认写入生效才记"已复制"，失败在界面上给出可见提示"""
            if ok:
                logger.info("已复制翻译结果到剪贴板")
                self._telemetry_count('copy_text')
                QTimer.singleShot(0, self._finish_after_copy)
            else:
                QTimer.singleShot(0, lambda: self._show_capture_toast(
                    '复制失败：剪贴板被占用，请重试'))

        clipboard.set_text_later(text, on_done=done)

    def _render_original_pixmap(self):
        """
        选区原图（不含译文覆盖）

        Returns:
            QPixmap 或 None
        """
        payload = self._result
        if payload is None or payload.get('image') is None:
            return None
        return result_render.pil_to_qpixmap(payload['image'])

    def _render_result_pixmap(self, mode=None):
        """
        合成结果图（选区底图 + 就地覆盖的译文），按图像物理像素绘制

        Args:
            mode (str 或 None): 显式指定覆盖模式；None 表示跟随当前展示模式

        Returns:
            QPixmap 或 None
        """
        payload = self._result
        if payload is None:
            return None
        image = payload['image']
        if image is None:
            return None
        mode = mode or self._mode
        base = result_render.pil_to_qpixmap(image)
        if base is None:
            logger.error("结果图转换失败（PIL → QPixmap），放弃本次导出")
            return None

        pixmap = QPixmap(image.width, image.height)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        if not painter.isActive():
            logger.error("结果图画布创建失败，放弃本次导出")
            return None
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            # 底图按需从 PIL 转换：常驻一份 1:1 QPixmap 等于把选区再存一遍
            painter.drawPixmap(0, 0, base)
            texts = payload.get('block_texts') or []
            if texts and mode != result_render.MODE_ORIGINAL:
                result_render.paint_blocks(
                    painter, image, payload.get('blocks') or [], texts,
                    QPoint(0, 0), mode, scale=1.0)
        except Exception as e:
            logger.exception(f"结果图合成失败: {e}")
            return None
        finally:
            painter.end()
        # 倍率必须在画完之后声明：setDevicePixelRatio 会改变 QPainter 的坐标系
        # （逻辑坐标 = 物理像素 / 倍率），先声明再按物理坐标绘制会把内容放大
        # 倍率倍、只剩左上 1/倍率² 的区域落在图内——150% 屏上保存/钉住的图
        # 就只剩原选区左上角那一块。绘制期间不声明，内容才是 1:1 物理像素。
        if self._scale > 1.0:
            pixmap.setDevicePixelRatio(self._scale)
        return pixmap

    def _image_pixmap(self, kind):
        """
        取可导出的图片：'original' 原图 / 'translated' 译图（整段译文）

        Args:
            kind (str): 'original' 或 'translated'

        Returns:
            QPixmap 或 None
        """
        if self.capture_only and self._capture_editor is not None:
            # 编辑态：标注已烧录进合成图，复制/保存/钉住都用这一张
            return self._capture_editor.finish_pixmap()
        if kind == 'translated':
            return self._render_result_pixmap(mode=result_render.MODE_TRANSLATED)
        return self._render_original_pixmap()

    def _pin_result(self):
        """把当前结果钉在屏幕上（原选区位置，1:1 像素）"""
        pixmap = (self._image_pixmap('original')
                  if self.capture_only else self._render_result_pixmap())
        if pixmap is None:
            return
        rect = self._result_rect or self.rect()
        # 遮罩局部坐标 → 屏幕坐标：副屏在主屏左侧/上方时桌面原点为负，
        # 不换算的话钉住的图会整体偏掉一个桌面原点
        PinWindow(
            pixmap,
            top_left=rect.topLeft() + self._desktop_rect.topLeft(),
            title='钉住的截图' if self.capture_only else '钉住的翻译结果',
            config_manager=self.config_manager)
        self._telemetry_count('pin')
        logger.info("结果已钉到屏幕")

    def _save_result(self):
        """保存当前展示模式的结果图（Ctrl+S）"""
        self._telemetry_count('save_image')
        self._save_pixmap(self._render_result_pixmap())

    def _save_image(self, kind):
        """工具条按钮：保存原图/译图（纯截图走 [Capture] 配置）"""
        pixmap = self._image_pixmap(kind)
        if pixmap is None:
            return
        self._telemetry_count('save_image')
        if self.capture_only:
            self._save_capture_pixmap(pixmap, title='保存截图')
        elif kind == 'translated':
            self._save_pixmap(pixmap, prefix='翻译结果', title='保存译图')
        else:
            self._save_pixmap(pixmap, prefix='截图原图', title='保存原图')

    def _copy_image(self, kind):
        """工具条按钮：复制原图/译图到剪贴板"""
        pixmap = self._image_pixmap(kind)
        if pixmap is None:
            return

        def done(ok):
            """确认写入生效才记日志并收起遮罩，失败在界面上给出可见提示"""
            if ok:
                label = '译图' if kind == 'translated' else '原图'
                logger.info(f"已复制{label}到剪贴板")
                self._telemetry_count('copy_image')
                QTimer.singleShot(0, self._finish_after_copy)
            else:
                QTimer.singleShot(0, lambda: self._show_capture_toast(
                    '复制失败：剪贴板被占用，请重试'))

        clipboard.set_pixmap_later(pixmap, on_done=done)

    def _save_pixmap(self, pixmap, prefix='翻译结果', title='保存翻译结果'):
        """
        保存结果图：统一走 [Capture] 配置（目录/格式/模板/快速保存/保存后动作）

        Args:
            pixmap (QPixmap 或 None): 要保存的图片；None 时直接返回
            prefix: 保留参数兼容旧调用（命名统一用 filename_template 模板）
            title (str): 文件对话框标题
        """
        if pixmap is None:
            return
        self._save_capture_pixmap(pixmap, title=title)

    def _handle_result_ctrl_key(self, event):
        """结果态下的 Ctrl 组合键"""
        key = event.key()
        if self.capture_only:
            # 纯截图没有文本可复制/无可对比的译图，复制的就是原图
            if key == Qt.Key_C:
                self._copy_image('original')
            elif key == Qt.Key_S:
                self._save_image('original')
            return
        if key == Qt.Key_C:
            self._copy_result()
        elif key == Qt.Key_S:
            self._save_result()

    def _handle_result_key(self, event):
        """结果态下的单键操作：T 切模式、1/2/3 直选、P 钉住、R 重试"""
        key = event.key()
        if self.capture_only:
            # 纯截图只有一种形态：保留钉住，模式切换/重试没有意义
            if key == Qt.Key_P:
                self._pin_result()
            return
        if key == Qt.Key_T:
            self._cycle_mode()
        elif key in (Qt.Key_1, Qt.Key_2, Qt.Key_3):
            index = int(key) - int(Qt.Key_1)
            self._set_mode(result_render.MODES[index])
        elif key == Qt.Key_P:
            self._pin_result()
        elif key == Qt.Key_R:
            self.retry_requested.emit()

    def mousePressEvent(self, event):
        """
        鼠标按下事件：编辑态先交给标注控制器，结果态再做边/角命中与段落命中
        """
        if event.button() == Qt.LeftButton:
            self._press_pos = QPoint(event.pos())
            # 编辑态先认选区的边/角：任何工具下抓住边框都是缩放选区，
            # 而不是在边框上落一笔标注
            if self.capture_only and self._capture_edit \
                    and self._begin_result_drag(event.pos(), resize_only=True):
                return
            if self.capture_only and self._capture_edit \
                    and self._capture_editor is not None \
                    and self._capture_editor.mouse_press(event.pos(), event.button()):
                return
            if self._begin_result_drag(event.pos()):
                return
            if self._handle_result_press(event.pos()):
                return
            self.begin = event.pos()
            self.end = event.pos()
            self.is_selecting = True
            self._active_snap_lines = None
            self.update()
        elif event.button() == Qt.RightButton:
            if self.capture_only and self._capture_edit \
                    and self._capture_editor is not None \
                    and self._capture_editor.mouse_press(event.pos(), event.button()):
                return
            # 已钉住段落时右键先取消段落选中（保留原习惯）
            if self._result is not None and self._pinned_paragraph is not None:
                self._pinned_paragraph = None
                self.update()
            elif self._result is not None or self._error \
                    or (self.capture_only and self._capture_edit):
                # 结果/失败/编辑态右键给操作菜单（复制/切模式/保存/钉住/重试/关闭），
                # 不再一刀切直接关掉整个遮罩导致结果丢失
                self._show_context_menu(event.globalPos())
            else:
                # 框选/加载阶段右键仍按惯例取消遮罩
                self._cancel_screenshot()

    def _show_context_menu(self, global_pos):
        """结果/失败/编辑态右键菜单：把常用动作集中到光标旁，关闭永远可选项"""
        from PyQt5.QtWidgets import QAction, QMenu
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setStyleSheet(
            'QMenu { background-color: #1e2430; color: #e5eaf2;'
            ' border: 1px solid #333d4f; padding: 4px; }'
            'QMenu::item:selected { background-color: #3b82f6; }')

        def add(text, slot, checkable=False, checked=False):
            act = QAction(text, menu)
            if checkable:
                act.setCheckable(True)
                act.setChecked(checked)
            act.triggered.connect(lambda _c=False, fn=slot: fn())
            menu.addAction(act)
            return act

        if self._result is not None and not self.capture_only:
            add('复制译文 (Ctrl+C)', lambda: self._copy_text_kind('translated'))
            add('复制原文', lambda: self._copy_text_kind('original'))
            menu.addSeparator()
            for mode_key in result_render.MODES:
                add(f'显示为：{result_render.MODE_LABELS[mode_key]}',
                    lambda mk=mode_key: self._set_mode(mk),
                    checkable=True, checked=(self._mode == mode_key))
            menu.addSeparator()

        if self._result is not None or (self.capture_only and self._capture_edit):
            if not self.capture_only:
                add('保存译图', lambda: self._save_image('translated'))
            add('保存原图' if not self.capture_only else '保存截图',
                lambda: self._save_image('original'))
            add('复制译图' if not self.capture_only else '复制截图',
                lambda: self._copy_image(
                    'translated' if not self.capture_only else 'original'))
            add('钉到屏幕 (P)', self._pin_result)
            menu.addSeparator()

        if not self.capture_only and (self._result is not None or self._error):
            add('重新识别并翻译 (R)', lambda: self.retry_requested.emit())
            menu.addSeparator()

        add('关闭遮罩 (Esc)', self._cancel_screenshot)
        menu.exec_(global_pos)
        if self.isVisible():
            self.activateWindow()
            self.setFocus()

    def _handle_result_press(self, pos):
        """
        结果/失败/加载态下的左键点击

        命中段落则切换选中；点在选区外则开始重新框选。

        Returns:
            bool: 是否已消费该事件
        """
        if not (self._result or self._error or self._loading):
            return False
        if self._result is not None:
            index = self._paragraph_at(pos)
            if index is not None:
                self._pinned_paragraph = None if self._pinned_paragraph == index else index
                self.update()
                return True
        # 选区之外：开始一次新的框选，工具条让位，结果数据保留以防误触
        self._hide_toolbar()
        self.setCursor(QCursor(Qt.CrossCursor))
        return False

    def mouseMoveEvent(self, event):
        """
        鼠标移动事件：编辑态画笔/草图优先，其次拖拽选区、结果态调整与悬停
        """
        self._cursor_pos = QPoint(event.pos())
        if self._drag_mode:
            # 选区拖动优先于标注：按住边框缩放时不能被画笔接走。
            # 拖动中的边线高亮由 _draw_result 按 _resize_edges 锁住，
            # 这里不能再算 hover，否则高亮会跟着新位置一闪一闪
            self._apply_adjust_drag(event.pos())
            self.update()
            return
        self._update_mark_hover(event.pos())
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None:
            consumed = self._capture_editor.mouse_move(event.pos())
            if consumed:
                # 编辑控制器接管了这次移动。图元正在拖动/落笔/擦除时光标归它；
                # 仅仅是悬停时，选区边线仍要给出缩放光标——按下时边框优先于
                # 任何标注工具，光标不提示的话等于「能拖但看不出能拖」
                if not self._capture_editor.is_busy():
                    self._update_result_cursor(event.pos(), edges_only=True)
                return
        if not self._capture_edit and self._result is None \
                and self._error is None:
            self._update_window_hover(event.pos())
            if not self.is_selecting:
                self.update()
        if self.is_selecting:
            self.end = event.pos()
            self.update()
        elif self._result is not None or self._error:
            if self._result is not None:
                index = self._paragraph_at(event.pos())
                if index != self._hover_paragraph:
                    self._hover_paragraph = index
                    self.update()
            self._update_result_cursor(event.pos())

    def wheelEvent(self, event):
        """
        滚轮：截图编辑态调整线宽 / 字号；翻译结果态切换原文/双语/译文

        与新手引导及 README 的承诺保持一致（结果态滚轮切显示模式）。
        """
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None:
            delta = event.angleDelta().y()
            if delta:
                self._capture_editor.wheel(1 if delta > 0 else -1)
            event.accept()
            return
        if self._result is not None and not self.is_selecting \
                and not self.capture_only:
            delta = event.angleDelta().y()
            if delta:
                now = time.monotonic()
                if now - self._last_wheel_mode_ts >= 0.2:
                    self._last_wheel_mode_ts = now
                    self._cycle_mode(1 if delta > 0 else -1)
            event.accept()
            return
        event.ignore()

    def mouseReleaseEvent(self, event):
        """
        鼠标释放事件：框选松手立即识别；拖动选区松手立即按新范围重新取景/识别
        """
        if event.button() != Qt.LeftButton:
            return
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None \
                and self._capture_editor.mouse_release(event.pos(), event.button()):
            return
        if self.is_selecting:
            self.end = event.pos()
            self.is_selecting = False
            self._active_snap_lines = None
            # 单击（几乎没拖）且悬停在某个窗口上：直接选中整个窗口
            # （纯截图与翻译模式都支持；结果态单击窗口外仍保持原有恢复逻辑）
            if self._window_hover_rect is not None \
                    and self._result is None and not self._loading \
                    and self._error is None and self._press_pos is not None:
                drag = (abs(self.end.x() - self._press_pos.x())
                        + abs(self.end.y() - self._press_pos.y()))
                if drag < self._MIN_SELECT_EDGE:
                    window = self._window_hover_rect
                    self.begin = QPoint(window.left(), window.top())
                    self.end = QPoint(window.left() + window.width(),
                                      window.top() + window.height())
            self._confirm_selection()
            return
        if not self._drag_mode:
            return

        start_rect = QRect(self._drag_start_rect)
        dragged_rect = QRect(self._result_rect or self._get_rect())
        self._drag_mode = None
        self._resize_edges = frozenset()
        self._active_snap_lines = None
        if dragged_rect.width() > self._MIN_SELECT_EDGE \
                and dragged_rect.height() > self._MIN_SELECT_EDGE:
            if dragged_rect != start_rect:
                # 松开即按新范围重裁：截图态重新取景，翻译态重新识别，
                # 都不把旧内容搬到新位置上去
                self._confirm_selection()
                return
        else:
            # 拖得太小：回到拖动前的范围，别把已有结果裁成一条缝
            self._result_rect = QRect(start_rect)
            self._set_selection_rect(start_rect)
        self._show_toolbar()
        # 拖动中的高亮是锁在 _resize_edges 上的，松手后按当前光标重新判定，
        # 否则鼠标已经挪开了却还留着一条亮边
        self._update_mark_hover(event.pos())
        self._update_result_cursor(event.pos())
        self.update()

    def _begin_result_drag(self, pos, resize_only=False):
        """
        结果态按下：命中边/角或选区内部时进入拖动调整

        Args:
            pos (QPoint): 按下的位置（遮罩局部逻辑坐标）
            resize_only (bool): 只认边/角。编辑态用它把「抓边框缩放选区」
                从标注工具手里抢过来，选区内部仍旧交给标注/平移

        Returns:
            bool: 是否已进入拖动；False 表示事件应继续交给段落命中/新框选
        """
        if self._loading or not (self._result is not None or self._error):
            return False
        rect = self._result_rect
        if rect is None:
            return False
        zone = self._hit_zone(pos, rect)
        if zone is None:
            return False
        if resize_only and zone[0] != 'resize':
            return False
        if zone[0] == 'move' and self._result is not None \
                and self._paragraph_at(pos) is not None:
            # 段落点击优先：按在段落上是查看该段卡片，不是拖动整个选区
            return False
        self._drag_mode, self._resize_edges = zone
        self._drag_origin = QPoint(pos)
        self._drag_start_rect = QRect(rect)
        # 进入拖动就把高亮锁在被抓的边上：拖动中不再算 hover，
        # 不锁的话高亮会跟着光标在新位置上一闪一闪
        self._hover_edges = (self._resize_edges if zone[0] == 'resize'
                             else frozenset())
        self._hover_mark = None
        self._start_mark_anim()
        if self._capture_editor is not None:
            # 选区要重取景，选中图元的手柄先收起来，免得两套手柄叠在一起
            self._capture_editor._clear_selection(update=False)
        self._hide_toolbar()
        self._update_result_cursor(pos)
        return True

    def _hit_zone(self, pos, rect=None):
        """结果选区命中测试：边/角 → resize，内部 → move"""
        if rect is None:
            rect = self._result_rect or self._get_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        hit = self._HANDLE_HIT
        within_x = rect.left() - hit <= pos.x() <= rect.right() + hit
        within_y = rect.top() - hit <= pos.y() <= rect.bottom() + hit
        dx_left = abs(pos.x() - rect.left())
        dx_right = abs(pos.x() - rect.right())
        dy_top = abs(pos.y() - rect.top())
        dy_bottom = abs(pos.y() - rect.bottom())

        edges = set()
        if within_y:
            if dx_left <= hit and dx_left <= dx_right:
                edges.add('l')
            elif dx_right <= hit:
                edges.add('r')
        if within_x:
            if dy_top <= hit and dy_top <= dy_bottom:
                edges.add('t')
            elif dy_bottom <= hit:
                edges.add('b')
        if edges:
            return 'resize', frozenset(edges)
        if rect.contains(pos):
            return 'move', frozenset()
        return None

    def _apply_adjust_drag(self, pos):
        """按拖拽位移缩放/移动选区，并夹在桌面内、至少保留 2 像素"""
        dx = pos.x() - self._drag_origin.x()
        dy = pos.y() - self._drag_origin.y()
        start = self._drag_start_rect
        edges = self._resize_edges

        if self._drag_mode == 'move':
            rect = QRect(start).translated(dx, dy)
            if rect.left() < 0:
                rect.moveLeft(0)
            if rect.top() < 0:
                rect.moveTop(0)
            if rect.right() >= self.screen_width:
                rect.moveRight(self.screen_width - 1)
            if rect.bottom() >= self.screen_height:
                rect.moveBottom(self.screen_height - 1)
        else:
            left = start.left() + (dx if 'l' in edges else 0)
            right = start.right() + (dx if 'r' in edges else 0)
            top = start.top() + (dy if 't' in edges else 0)
            bottom = start.bottom() + (dy if 'b' in edges else 0)
            left = max(0, min(left, self.screen_width - 1))
            right = max(0, min(right, self.screen_width - 1))
            top = max(0, min(top, self.screen_height - 1))
            bottom = max(0, min(bottom, self.screen_height - 1))
            # 拖过对边时停住而不是翻转：翻转会让选区在手里"跳"一下
            if left > right - 1:
                if 'l' in edges:
                    left = right - 1
                else:
                    right = left + 1
            if top > bottom - 1:
                if 't' in edges:
                    top = bottom - 1
                else:
                    bottom = top + 1
            rect = QRect(QPoint(left, top), QPoint(right, bottom))

        snapped, guides = self._snap_rect(rect)
        self._active_snap_lines = guides or None
        self._result_rect = QRect(snapped)
        self._set_selection_rect(snapped)

    @staticmethod
    def _cursor_for_edges(edges):
        """边集合 → 对应方向的缩放光标"""
        horizontal = 'l' in edges or 'r' in edges
        vertical = 't' in edges or 'b' in edges
        if horizontal and vertical:
            if ('l' in edges and 't' in edges) \
                    or ('r' in edges and 'b' in edges):
                return Qt.SizeFDiagCursor
            return Qt.SizeBDiagCursor
        if horizontal:
            return Qt.SizeHorCursor
        return Qt.SizeVerCursor

    def _update_result_cursor(self, pos, edges_only=False):
        """
        结果态光标反馈：拖动中/可缩放边角/可移动内部/选区外重新框选

        Args:
            pos (QPoint): 光标位置（遮罩局部逻辑坐标）
            edges_only (bool): 只为边/角设置缩放光标，其余位置不动。编辑态下
                标注控制器已经接管了移动事件时用它补光标，不能把工具光标冲掉
        """
        if self._loading:
            return
        if self._drag_mode == 'move':
            self.setCursor(QCursor(Qt.SizeAllCursor))
            return
        if self._drag_mode == 'resize':
            self.setCursor(QCursor(self._cursor_for_edges(self._resize_edges)))
            return
        if self._result is None and self._error is None:
            return
        zone = self._hit_zone(pos)
        if edges_only:
            # 只在命中边/角时改光标，其余位置留给当前持有者（标注控制器），
            # 否则编辑态下会把画笔/取色器自己的光标冲掉
            if zone is not None and zone[0] == 'resize':
                self.setCursor(QCursor(self._cursor_for_edges(zone[1])))
            return
        if zone is None:
            self.setCursor(QCursor(Qt.CrossCursor))
        elif zone[0] == 'resize':
            self.setCursor(QCursor(self._cursor_for_edges(zone[1])))
        elif self.capture_only and self._capture_edit:
            editor = self._capture_editor
            if editor is not None and (editor.eyedropper_mode
                                       or editor.tool != TOOL_SELECT):
                # 选区内部是落笔/取色的地方，保持工具自己的光标
                return
            self.setCursor(QCursor(Qt.SizeAllCursor))
        elif self._result is not None and self._paragraph_at(pos) is not None:
            self.setCursor(QCursor(Qt.ArrowCursor))
        else:
            self.setCursor(QCursor(Qt.SizeAllCursor))

    def _set_selection_rect(self, rect):
        """把选区矩形写回 begin/end 两个端点（end 为开区间上界）"""
        self.begin = QPoint(rect.left(), rect.top())
        self.end = QPoint(rect.left() + rect.width(), rect.top() + rect.height())

    def _confirm_selection(self):
        """确认当前选区：有效则发起识别，太小则取消（框选松手与结果态重识别共用）"""
        self._drag_mode = None
        self._resize_edges = frozenset()
        # 用吸附后的矩形裁剪，与用户在遮罩上看到的选择完全一致
        raw = self._get_rect()
        rect, _ = self._snap_rect(raw)
        self._active_snap_lines = None
        logger.info(f"选择区域: x={rect.x()}, y={rect.y()}, "
                    f"width={rect.width()}, height={rect.height()}")

        if rect.width() <= self._MIN_SELECT_EDGE \
                or rect.height() <= self._MIN_SELECT_EDGE:
            if self._loading:
                # 等结果期间的误触小拖拽：遮罩关掉等于把在途请求一起丢掉，
                # 用户看到的就是一片空白 + 白等几秒，这里保持加载画面不动
                self.setCursor(QCursor(Qt.ArrowCursor))
                self.update()
                return
            if self._result is not None:
                # 结果态下的误触小拖拽：回到原结果展示
                self._show_toolbar()
                self.setCursor(QCursor(Qt.ArrowCursor))
                self.update()
                return
            if time.monotonic() - self._opened_ts < 0.35:
                # 遮罩刚立起来时的第二击（托盘双击、连按两次热键落在遮罩上）
                # 不能当成“用户不想截图了”把遮罩关掉
                logger.debug("忽略遮罩刚弹出时的微选区取消")
                self._press_pos = None
                self.update()
                return
            logger.info("选择区域太小，取消截图")
            self.screenshot_canceled.emit()
            self.close()
            return

        if self.full_screen is None:
            # 背景截图缺失时无法裁剪，直接取消，避免在Qt槽内抛出未捕获异常
            logger.warning("全屏背景截图不可用，取消截图")
            self._cancel_screenshot()
            return

        # 全屏图是物理像素，选区是逻辑坐标，按映射换算开区间裁剪框（右/下沿开区间，
        # 不能用 right()/bottom() 闭区间，否则会少裁一像素，高分屏下切掉首尾字符）
        image_w, image_h = self.full_screen.size
        box = self.local_rect_to_image_box(rect)
        if box[2] <= box[0] or box[3] <= box[1]:
            # 缩放换算后落不到有效像素（例如选区贴在桌面最右/下沿之外）
            logger.warning(f"选区换算到抓拍图后为空: {box}，取消截图")
            self._cancel_screenshot()
            return
        # crop 与原图共享像素缓冲，必须 copy；整屏图保留到遮罩关闭，
        # 结果态拖动调整后要按新范围重新裁剪，不能提前释放
        screenshot = self.full_screen.crop(box).copy()
        logger.info(f"截图完成，大小: {screenshot.width}x{screenshot.height}")

        # 遮罩不关闭：先用本次裁剪图冻结选区做加载提示，结果回来后就地覆盖
        self._request_id += 1
        self._result = None
        self._error = None
        self._error_title = '处理失败'
        self._diagnosis = ''
        self._blocks = []
        self._paragraphs = []
        self._result_rect = QRect(rect)
        # 失败态兜底动作要用的现场：本次选区原图与（尚未产出的）原文
        self._pending_image = screenshot
        self._pending_region = QRect(rect)
        self._pending_text = ''
        self._loading_stage = 'ocr'
        self._set_selection_rect(rect)
        self._scale = screenshot.width / max(1, rect.width())
        self._scale_y = screenshot.height / max(1, rect.height())
        self._crop_pixmap = result_render.pil_to_qpixmap(screenshot, dpr=self._scale)
        self.setCursor(QCursor(Qt.ArrowCursor))

        if self.capture_only:
            # 纯截图：不发起识别与翻译，裁剪图本身就是结果；进入编辑态
            self.region_committed.emit(QRect(rect))
            self.show_result({
                'original_text': '', 'translated_text': '',
                'blocks': [], 'block_texts': [],
                'image': screenshot, 'region': QRect(rect),
                'languages': [], 'target_lang': None,
                'request_id': self._request_id, 'error': None,
            })
            return

        # 遮罩不关闭：先用本次裁剪图冻结选区做加载提示，结果回来后就地覆盖
        self._loading = True
        self._hide_toolbar()
        self.region_selected.emit(screenshot, QRect(rect))
        self._start_loading_spinner()
        self.update()

    def keyPressEvent(self, event):
        """
        键盘按下事件
        """
        if self.capture_only and self._capture_edit \
                and self._capture_editor is not None \
                and self._capture_editor.key_press(event):
            # 编辑态的 Ctrl+Z / Ctrl+Y 已消费
            return
        if event.key() == Qt.Key_Escape:
            # 按下ESC键，取消截图
            self._cancel_screenshot()
        elif self._result is not None and event.modifiers() & Qt.ControlModifier:
            self._handle_result_ctrl_key(event)
        elif self._result is not None and not self.is_selecting:
            self._handle_result_key(event)
        elif self._error and event.key() == Qt.Key_R:
            self.retry_requested.emit()

    def closeEvent(self, event):
        """
        遮罩关闭：整屏与选区冻结图是整个遮罩最大的两块内存，立刻放掉

        Args:
            event (QCloseEvent): Qt 关闭事件对象
        """
        # 兜底收尾：正常关闭路径（取消 / 看完 / 复制）此前已经 finish 过，
        # 这里是给"被外部直接关掉/退出程序"留的出口，事件不会悬着不落盘
        self._finish_telemetry('destroyed')
        self._frozen_pixmap = None
        self._crop_pixmap = None
        self.full_screen = None
        self._stop_loading_spinner()
        if self._capture_editor is not None:
            self._capture_editor._stop_hover_anim()
        self._capture_editor = None
        self._capture_toolbar = None
        self._failure_toolbar = None
        self._pending_image = None
        self._pending_region = None
        self._pending_text = ''
        self.hide_scroll_banner()
        if self._capture_watchdog is not None:
            self._capture_watchdog.stop()
        if self._toast_timer is not None:
            self._toast_timer.stop()
            self._toast_timer = None
        if self._hover_timer is not None:
            self._hover_timer.stop()
            self._hover_timer = None
        if self._pref_timer is not None:
            self._pref_timer.stop()
            self._pref_timer = None
        super().closeEvent(event)

    def _telemetry_count(self, name, step=1):
        """记一次用户动作（copy_text / save_image / pin / mode_switch …）"""
        session = getattr(self, '_telemetry', None)
        if session is not None:
            session.count(name, step)

    def _finish_telemetry(self, close_reason, outcome=None):
        """
        收尾本次会话的埋点（幂等）

        必须在发取消信号 / 关闭之前调用：管理器收到信号后会走兜底收尾，
        由遮罩先 finish 才能把结束原因写准。
        """
        session = getattr(self, '_telemetry', None)
        if session is not None and not session.finished:
            session.finish(outcome=outcome, close_reason=close_reason)

    def _finish_after_copy(self):
        """复制成功后收起遮罩：内容已在剪贴板，留着只会继续挡屏"""
        logger.info("内容已复制到剪贴板，关闭截图遮罩")
        self._finish_telemetry('copied')
        self.screenshot_canceled.emit()
        self.close()

    def _cancel_screenshot(self):
        """
        取消截图

        日志与埋点必须区分两种"关闭"：还没出结果就放弃，与看完结果后收起。
        混在一起既看不出真实放弃率，也让耗时与漏斗统计失真。
        """
        if self._result is not None or self._error or self._loading:
            logger.info("结果态关闭遮罩（用户看完了结果）")
            self._finish_telemetry('result_closed')
        elif self._capture_edit:
            logger.info("截图编辑态关闭遮罩")
            self._finish_telemetry('edit_closed')
        else:
            logger.info("选区阶段取消截图（未产生结果）")
            self._finish_telemetry('canceled', outcome='canceled')
        # 发送取消信号
        self.screenshot_canceled.emit()
        # 关闭窗口
        self.close()

    def _get_rect(self):
        """
        获取选择区域的矩形

        Returns:
            QRect: 选择区域
        """
        x = min(self.begin.x(), self.end.x())
        y = min(self.begin.y(), self.end.y())
        width = abs(self.begin.x() - self.end.x())
        height = abs(self.begin.y() - self.end.y())
        return QRect(x, y, width, height)




