#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
评审全量修复的专项回归测试（离线可跑）

覆盖：
- 「测试翻译」内存配置快照隔离与独占 Session 关闭
- TranslationManager Session 代际淘汰与常驻逐块池复用
- 键盘钩子 suppress=True 透传、监听器重建保留全部热键容器
- 快捷键汇总区分占用冲突与服务不可用、QSpinBox 滚轮免疫
- 钉住窗拖边缩放与快速保存参数传递
- 长截图上限提前收尾标记、快速保存防重名
- 遮罩初始防误关窗口、结果态三态切换与右键菜单
- 复杂背景取色中位数回退、工具条溢出可逆恢复
"""

import os
import threading
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtGui import QColor, QKeyEvent, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QApplication, QMessageBox


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """所有配置/缓存/日志都落到每条用例的临时目录，绝不污染项目根"""
    from managers import app_paths, cache_manager as cache_module

    root = str(tmp_path)
    monkeypatch.setattr(app_paths, 'data_dir', lambda: root)
    monkeypatch.setattr(app_paths, 'config_file',
                        lambda: os.path.join(root, 'config.ini'))
    monkeypatch.setattr(app_paths, 'cache_file',
                        lambda: os.path.join(root, 'translation_cache.json'))
    monkeypatch.setattr(app_paths, 'log_file',
                        lambda: os.path.join(root, 'screenshot_translation.log'))
    monkeypatch.setattr(cache_module.cache_manager, 'cache_file',
                        os.path.join(root, 'translation_cache.json'))
    return root


@pytest.fixture(autouse=True)
def no_modal_boxes(monkeypatch):
    for name in ('information', 'critical', 'warning'):
        monkeypatch.setattr(QMessageBox, name,
                            staticmethod(lambda *a, **k: QMessageBox.Ok))


@pytest.fixture()
def main_app(qapp):
    from config import ConfigManager
    from main import MainApp
    from managers.translation import TranslationManager

    app = MainApp()
    app.app = qapp
    app.config_manager = ConfigManager()
    app.translation_manager = TranslationManager(app.config_manager)
    app.hotkey_manager = None
    yield app
    app.config_window = None
    app.translation_manager.close()


@pytest.fixture()
def win(main_app, qapp):
    from main import ConfigWindow

    window = ConfigWindow(main_app)
    yield window
    window.close()
    qapp.processEvents()


# ------------------------------------------------------------- 测试翻译隔离


def test_snapshot_isolates_unsaved_form_values_from_live_config(win):
    combo = win.api_type_combo
    combo.setCurrentIndex(combo.findData('libretranslate'))
    QApplication.processEvents()
    edit = win._api_field_edits['libretranslate_url']
    edit.setText('http://uncommitted-secret.example:9876')

    snapshot = win._build_test_config_snapshot()
    snap_values = [str(v) for s in snapshot.config.sections()
                   for _k, v in snapshot.config.items(s)]
    live_values = [str(v) for s in win.config_manager.config.sections()
                   for _k, v in win.config_manager.config.items(s)]
    assert any('uncommitted-secret.example' in v for v in snap_values)
    assert not any('uncommitted-secret.example' in v for v in live_values)

    # 测试后任意一次无关 setter 触发落盘，也不能把测试值带进配置文件
    win.config_manager.set_last_notified_version('9.9.9')
    with open(win.config_manager.config_file, encoding='utf-8') as fh:
        assert 'uncommitted-secret.example' not in fh.read()


def test_run_test_translation_uses_snapshot_and_closes_session(win, monkeypatch):
    import requests
    import main as main_module
    from managers import providers

    real_session = requests.Session
    created = []

    class TrackingSession(real_session):
        def __init__(self):
            super().__init__()
            self.was_closed = False
            created.append(self)

        def close(self):
            self.was_closed = True
            super().close()

    seen = {}

    class FakeProvider:
        def __init__(self, config_manager=None, session=None):
            seen['cm'] = config_manager
            seen['session'] = session

        def translate(self, text, source='auto', target='zh'):
            return '你好'

    monkeypatch.setattr('requests.Session', TrackingSession)
    monkeypatch.setattr(providers.provider_registry, 'get',
                        staticmethod(lambda name: FakeProvider))
    dispatched = []
    monkeypatch.setattr(main_module.qt_dispatcher, 'dispatch_to_main_thread',
                        lambda fn, *args: dispatched.append((fn, args)))

    snapshot = win._build_test_config_snapshot()
    win._run_test_translation('libretranslate', 'zh', snapshot)

    assert seen['cm'] is snapshot, '测试翻译应使用隔离快照而非实时配置'
    assert seen['session'] is created[0]
    assert created[0].was_closed is True, '测试翻译结束后独占 Session 必须关闭'
    assert dispatched and dispatched[-1][1][0].startswith('✅')


# ------------------------------------------------------------- 翻译并发池与 Session


def test_session_generation_and_persistent_block_pool():
    from managers.translation import TranslationManager

    tm = TranslationManager()
    try:
        s1 = tm._session_for_thread()
        assert tm._session_for_thread() is s1, '同一线程未换配置时应复用 Session'

        tm.reload_config()
        s2 = tm._session_for_thread()
        assert s2 is not s1, 'reload_config 后线程应换用新 Session，不再用已关闭的旧 Session'

        r1 = tm.map_in_block_pool(lambda x: x * 2, [1, 2, 3, 4])
        pool = tm._block_pool
        r2 = tm.map_in_block_pool(lambda x: x + 1, [10, 20], workers=2)
        assert r1 == [2, 4, 6, 8] and r2 == [11, 21]
        assert tm._block_pool is pool, '常驻逐块池必须跨任务复用而不是每次新建'

        tm.close()
        assert tm._block_pool is None
    finally:
        tm.close()


# ------------------------------------------------------------- 热键


def test_keyboard_hook_requests_suppress_and_survives_without_suppress(monkeypatch):
    import managers.hotkey as hotkey_mod

    class FakeWithSuppress:
        def __init__(self):
            self.calls = []

        def add_hotkey(self, hotkey, callback, args=None, suppress=False):
            self.calls.append((hotkey, suppress))
            return len(self.calls)

    fake = FakeWithSuppress()
    monkeypatch.setattr(hotkey_mod, 'keyboard', fake)
    mgr = hotkey_mod.HotkeyManager()
    mgr.hotkey = 'ctrl+alt+z'
    assert mgr._register_keyboard() is True
    assert fake.calls[-1] == ('ctrl+alt+z', True), '键盘钩子必须开启 suppress 防按键透传'

    class FakeNoSuppress:
        def __init__(self):
            self.calls = []

        def add_hotkey(self, hotkey, callback, args=None):
            self.calls.append(hotkey)
            return 1

    fake_old = FakeNoSuppress()
    monkeypatch.setattr(hotkey_mod, 'keyboard', fake_old)
    mgr._hotkey_handle = None
    assert mgr._register_keyboard() is True
    assert fake_old.calls == ['ctrl+alt+z']


def test_revive_listener_preserves_all_hotkey_containers(monkeypatch):
    import managers.hotkey as hotkey_mod

    class FakeListener:
        def __init__(self):
            self.nonblocking_hotkeys = {}
            self.blocking_hotkeys = {}
            self.filtered_modifiers = {}
            self.blocking_hooks = []
            self.listening = True
            self.started = 0

        def start_if_necessary(self):
            self.started += 1

    old = FakeListener()
    old.nonblocking_hotkeys['a'] = [lambda: None]
    old.nonblocking_hotkeys['b'] = [lambda: None]
    old.filtered_modifiers['ctrl'] = [lambda: None]

    fake_kb = SimpleNamespace(_listener=old, _hotkeys={'a': 1, 'b': 2})
    monkeypatch.setattr(hotkey_mod, 'keyboard', fake_kb)
    monkeypatch.setattr(hotkey_mod.HotkeyManager,
                        '_clear_keyboard_state', staticmethod(lambda: None))

    mgr = hotkey_mod.HotkeyManager()
    mgr.hotkey = 'ctrl+alt+z'
    mgr._hotkey_handle = 99  # 已有有效句柄时重建无需重走 add_hotkey
    mgr._revive_keyboard_listener()

    new_listener = fake_kb._listener
    assert isinstance(new_listener, FakeListener) and new_listener is not old
    assert new_listener.nonblocking_hotkeys is old.nonblocking_hotkeys
    assert new_listener.filtered_modifiers is old.filtered_modifiers
    assert len(new_listener.nonblocking_hotkeys) == 2
    assert old.listening is False
    assert new_listener.started == 1
    assert fake_kb._hotkeys == {'a': 1, 'b': 2}, '容器迁移分支不能清空全局热键表'


# ------------------------------------------------------------- 设置页滚轮与状态汇总


def test_spinbox_wheel_is_forwarded_without_changing_value(win):
    spin = win.capture_quality_spin
    spin.setValue(75)
    scroll_value = spin.value()
    event = QWheelEvent(QPoint(5, 5), QPoint(5, 5), QPoint(0, 0), QPoint(0, 120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    assert win.eventFilter(spin, event) is True
    assert spin.value() == scroll_value


def test_hotkey_summary_distinguishes_unavailable_from_conflict(win):
    stub = SimpleNamespace(
        native_backend=SimpleNamespace(conflict=False),
        status_hint=lambda: ('已由系统注册', False),
        hotkey='ctrl+alt+z')
    for attr in ('hotkey_manager', 'capture_hotkey_manager', 'text_hotkey_manager',
                 'fullscreen_hotkey_manager', 'window_hotkey_manager',
                 'repeat_hotkey_manager'):
        setattr(win.main_app, attr, stub)
    win.main_app.repeat_hotkey_manager = None
    win._refresh_hotkey_status()

    text = win.hotkey_summary_label.text()
    assert '不可用' in text
    assert '被其它程序占用' not in text
    assert win.hotkey_autofix_button.isEnabled() is False

    # 换成真实占用冲突时：文案提示占用且一键换组合可用
    win.main_app.hotkey_manager = SimpleNamespace(
        native_backend=SimpleNamespace(conflict=True),
        status_hint=lambda: ('快捷键 alt+z 被占用', True),
        hotkey='alt+z')
    win._refresh_hotkey_status()
    assert '被其它程序占用' in win.hotkey_summary_label.text()
    assert win.hotkey_autofix_button.isEnabled() is True


# ------------------------------------------------------------- 钉住窗与快速保存


def test_pin_window_edge_resize_close_button_and_save_modes(qapp, monkeypatch):
    from managers import capture_output
    from managers.pin_window import PinWindow

    pix = QPixmap(200, 120)
    pix.fill(Qt.red)
    pin = PinWindow(pix, config_manager=None)
    try:
        base_geo = pin.geometry()
        pin._resize_dir = 'r'
        pin._resize_start = (QPoint(0, 0), QRect(base_geo))
        pin._apply_resize(QPoint(40, 0))
        assert pin.width() == base_geo.width() + 40
        assert pin.height() == base_geo.height()

        # 左边往右拖过头时不能缩到最小宽度以下，也不能越过右边
        pin._resize_dir = 'l'
        pin._resize_start = (QPoint(0, 0), QRect(pin.geometry()))
        right_before = pin.geometry().right()
        pin._apply_resize(QPoint(5000, 0))
        assert pin.width() >= 40
        assert pin.geometry().right() == right_before
        pin._resize_start = None
        pin._resize_dir = ''

        close_rect = pin._close_rect()
        assert close_rect.right() <= pin.width() and close_rect.top() == 4

        # _save 的 quick 模式控制
        captured = []
        monkeypatch.setattr(capture_output, 'save_pixmap',
                            lambda pixmap, **kw: captured.append(kw))

        class Cfg:
            def get_capture_option(self, name, fallback=None):
                return 'true' if name == 'quick_save' else fallback

        pin._config_manager = Cfg()
        pin._save()  # 默认走 quick_save 配置
        pin._save(quick=False)  # 「保存到文件…」强制弹对话框
        assert captured[0]['quick'] is True
        assert captured[1]['quick'] is False
    finally:
        pin.close()


def test_quick_save_generates_unique_names(qapp, tmp_path):
    from managers import capture_output

    pix = QPixmap(20, 20)
    pix.fill(QColor('#336699'))
    p1 = capture_output.save_pixmap(
        pix, fmt='png', directory=str(tmp_path), template='fixed', quick=True)
    p2 = capture_output.save_pixmap(
        pix, fmt='png', directory=str(tmp_path), template='fixed', quick=True)
    assert p1 and p2 and p1 != p2
    assert os.path.exists(p1) and os.path.exists(p2)


# ------------------------------------------------------------- 长截图


def test_scroll_limit_marks_truncated_and_stops_within_max_height():
    from managers import capture_scroll

    raw = os.urandom(200 * 900 * 3)
    from PIL import Image
    page = Image.frombytes('RGB', (200, 900), raw)
    frames = [page.crop((0, y, 200, y + 200)) for y in (0, 60, 120, 180, 240)]
    finish = threading.Event()
    index = {'i': 0}

    def grab(_ctx):
        i = index['i']
        if i >= len(frames):
            finish.set()
            return frames[-1]
        index['i'] += 1
        return frames[i]

    progress = capture_scroll.ScrollProgress(200)
    image = capture_scroll.capture_scrolling(
        {'crop_box': (0, 0, 200, 200)}, frames[0], poll_ms=0, max_height=230,
        finish_event=finish, grabber=grab, progress=progress)
    assert image is not None
    assert progress.truncated is True
    assert progress.stop_reason == 'max_height'
    assert image.height <= 230
    assert '未完整' in progress.hint


def test_on_scroll_finished_shows_truncated_notice_on_result_window(
        qapp, monkeypatch):
    from managers import capture_session as cs_mod
    from managers import scroll_result
    from PIL import Image

    # 不走真实剪贴板/存盘
    monkeypatch.setattr(cs_mod, '_clipboard',
                        lambda: SimpleNamespace(set_pixmap_later=lambda *a, **k: None))

    class FakeWindow:
        def __init__(self):
            self.notice = None

        def set_notice(self, text):
            self.notice = text

    fake_win = FakeWindow()
    monkeypatch.setattr(scroll_result, 'show_scroll_result',
                        lambda pixmap, config_manager=None: fake_win)
    monkeypatch.setattr('managers.screenshot.ScreenshotWidget.close',
                        lambda self: None)

    widget = _make_widget(qapp, capture_only=True)
    try:
        widget._scroll_truncated = True
        widget.on_scroll_finished(Image.new('RGB', (60, 400), 'white'))
        assert fake_win.notice and '未包含全部滚动内容' in fake_win.notice
    finally:
        widget.close()


# ------------------------------------------------------------- 遮罩交互与渲染


def _make_widget(qapp, capture_only=False):
    from managers.screenshot import ScreenshotWidget

    widget = ScreenshotWidget(capture_only=capture_only, grab_desktop=False)
    widget._opened_ts = 0.0  # 默认视为已弹出很久，测试可按需改回当前时间
    return widget


def test_overlay_initial_window_blocks_second_click_cancel(qapp):
    widget = _make_widget(qapp)
    try:
        canceled = []
        widget.screenshot_canceled.connect(lambda: canceled.append(1))
        widget.begin = QPoint(100, 100)
        widget.end = QPoint(102, 101)

        import time
        widget._opened_ts = time.monotonic()
        widget._confirm_selection()
        assert canceled == [], '遮罩刚弹出 0.35s 内的微选区不得触发取消'

        widget._opened_ts = time.monotonic() - 1.0
        widget._confirm_selection()
        assert canceled == [1], '过了保护窗口后微选区应按原逻辑取消'
    finally:
        widget.close()


def test_result_context_menu_and_mode_cycle(qapp, monkeypatch):
    from PyQt5.QtWidgets import QMenu
    from managers import result_render

    widget = _make_widget(qapp)
    try:
        widget._result = {
            'original_text': 'hello', 'translated_text': '你好',
            'block_texts': ['你好'], 'blocks': [],
        }
        widget._mode = result_render.MODE_TRANSLATED
        widget._cycle_mode(1)
        first = widget._mode
        widget._cycle_mode(-1)
        assert widget._mode == result_render.MODE_TRANSLATED
        assert first != result_render.MODE_TRANSLATED

        shown = []
        monkeypatch.setattr(QMenu, 'exec_', lambda self, *a: shown.append(self))
        widget._show_context_menu(QPoint(200, 200))
        assert shown and shown[0].actions(), '右键菜单应包含可用动作项'
    finally:
        widget.close()


def test_dominant_colors_median_on_noisy_background(qapp):
    from managers import result_render as rr

    # 外扩环带中混入大量高饱和杂色像素但没有任何单一颜色占众数多数：
    # 中位数不应被某一个极端彩色像素带偏
    from PIL import Image
    img = Image.new('RGB', (60, 60), (245, 245, 245))
    px = img.load()
    for i in range(60):
        px[i, 0] = (255, 0, 0)
        px[i, 59] = (0, 255, 0)
    bg, _fg = rr.dominant_colors(img, QRect(10, 10, 40, 40), 1.0)
    assert bg.red() > 200 and bg.green() > 200 and bg.blue() > 200


def test_toolbar_overflow_menu_recovers_full_width(qapp):
    from managers.overlay_toolbar import OverlayToolbar

    bar = OverlayToolbar(None, [('zh', '中文'), ('en', '英文')])
    try:
        full = bar.fit_width(2000)
        bar.fit_width(full - 120)
        # 轻度收窄先收图片/文本导出图标，语言下拉应仍然保留，且出现 » 按钮
        assert not bar.overflow_button.isHidden(), '超宽时应显示 » 溢出按钮'
        assert not bar.lang_combo.isHidden(), '语言下拉不应最先被精简'
        assert bar.copy_translated_image_button.isHidden()

        restored = bar.fit_width(full)
        assert restored == full
        assert bar.overflow_button.isHidden()
        assert not bar.lang_combo.isHidden()
        assert not bar.copy_translated_image_button.isHidden()
    finally:
        bar.close()


# ------------------------------------------------------------- 追加 5 项专项整改回归


def test_run_screenshot_ignores_early_toggle_but_keeps_explicit_cancel(qapp):
    """托盘双击第二击走 _run_screenshot toggle 分支时 <0.35s 不闪关；超时/明确取消照常关"""
    import time
    from managers.screenshot import ScreenshotManager

    class ToggleWidget:
        def __init__(self):
            self._opened_ts = time.monotonic()
            self.closed = False
            self.activated = 0

        def isVisible(self):
            return True

        def activateWindow(self):
            self.activated += 1

        def raise_(self):
            pass

        def close(self):
            self.closed = True

        def deleteLater(self):
            pass

    manager = ScreenshotManager()
    widget = ToggleWidget()
    manager._screenshot_widget = widget
    manager._run_screenshot()
    assert not widget.closed and manager._screenshot_widget is widget, \
        '遮罩刚弹出 <0.35s 内的重复触发不应把遮罩取消'
    assert widget.activated >= 1

    widget._opened_ts = time.monotonic() - 1.0
    manager._run_screenshot()
    assert widget.closed and manager._screenshot_widget is None, \
        '0.35s 后再次触发截图仍应保留原有 toggle 取消行为'

    # Esc / 关闭按钮走 _release_screenshot_widget 直连路径，刚打开也必须立刻关
    widget2 = ToggleWidget()
    manager._screenshot_widget = widget2
    manager._release_screenshot_widget()
    assert widget2.closed and manager._screenshot_widget is None

    from managers.screenshot import ScreenshotWidget
    real_w = ScreenshotWidget(grab_desktop=False)
    try:
        real_w._opened_ts = time.monotonic()
        canceled = []
        real_w.screenshot_canceled.connect(lambda: canceled.append(True))
        real_w._cancel_screenshot()  # Esc 键调用的同一入口
        assert canceled == [True], 'Esc 明确取消不能被初始保护窗口拦截'
    finally:
        real_w.close()
        real_w.deleteLater()


def test_spinbox_keyboard_hints_and_focus_highlight(win, qapp):
    from PyQt5.QtWidgets import QDoubleSpinBox, QSpinBox
    from managers import styles

    spins = win.findChildren(QSpinBox) + win.findChildren(QDoubleSpinBox)
    assert spins, '设置页应有数值框'
    for spin in spins:
        assert '方向键' in spin.toolTip() and '滚轮' in spin.toolTip(), \
            f'数值框缺少键盘输入提示: {spin.toolTip()}'
    sheet = styles.style_sheet()
    assert 'QSpinBox:focus' in sheet and 'QSpinBox:hover' in sheet
    assert 'QDoubleSpinBox:focus' in sheet


def test_exterior_rects_partition_exact(qapp):
    """选区外 4 块互补矩形拼起来恰好等于容器减去选区，无重叠无漏画"""
    from PyQt5.QtGui import QImage, QPainter
    from managers.screenshot import exterior_rects

    container = QRect(0, 0, 40, 30)
    cases = [
        QRect(10, 5, 12, 8),
        QRect(0, 0, 10, 10),      # 贴左上角
        QRect(20, 15, 20, 15),    # 贴右下
        QRect(0, 0, 40, 30),      # 等于整个容器（无外部）
    ]
    for inner in cases:
        parts = exterior_rects(container, inner)
        assert sum(p.width() * p.height() for p in parts) == \
            40 * 30 - inner.width() * inner.height()
        # 真实光栅填充验证：外部像素全部着白、选区内部仍为黑
        img = QImage(40, 30, QImage.Format_RGB32)
        img.fill(Qt.black)
        p = QPainter(img)
        for part in parts:
            p.fillRect(part, Qt.white)
        p.end()
        for y in range(30):
            for x in range(40):
                should_white = not inner.contains(x, y)
                assert (img.pixelColor(x, y) == QColor(Qt.white)) == should_white, \
                    f'像素({x},{y})覆盖与互补关系不符'


def test_draw_frozen_region_uses_local_source_without_overdraw(qapp):
    """局部贴图只写目标矩形区域，选区外像素保持底稿不变且颜色来自源图对应位置"""
    from PIL import Image
    from PyQt5.QtGui import QImage, QPainter
    from managers import result_render as rr
    from managers.screenshot import ScreenshotWidget

    widget = ScreenshotWidget(grab_desktop=False)
    try:
        widget.resize(400, 300)
        widget.screen_width, widget.screen_height = 400, 300
        widget._desktop_rect = QRect(0, 0, 400, 300)
        pil_img = Image.new('RGB', (400, 300), (200, 30, 40))
        widget._frozen_pixmap = rr.pil_to_qpixmap(pil_img, dpr=1.0)
        widget._grab_scale = widget._grab_scale_y = 1.0

        canvas = QImage(400, 300, QImage.Format_ARGB32)
        canvas.fill(QColor(10, 200, 60))
        painter = QPainter(canvas)
        widget._draw_frozen_region(painter, QRect(100, 80, 120, 60))
        painter.end()

        assert canvas.pixelColor(150, 110) == QColor(200, 30, 40)
        assert canvas.pixelColor(90, 110) == QColor(10, 200, 60), '目标矩形左侧被越界绘制'
        assert canvas.pixelColor(230, 110) == QColor(10, 200, 60), '目标矩形右侧被越界绘制'
        assert canvas.pixelColor(150, 145) == QColor(10, 200, 60), '目标矩形下沿外被越界绘制'
    finally:
        widget.close()
        widget.deleteLater()


def test_mixed_dpr_desktop_bounds_and_calibration_mapping(qapp, monkeypatch):
    """混合 DPR 不再退回主屏；校准后局部↔物理↔图像坐标往返对齐，可用工作区正确"""
    from PIL import Image
    from managers.screenshot import ScreenshotWidget, desktop_bounds

    s1 = SimpleNamespace(geometry=lambda: QRect(0, 0, 1280, 720),
                         devicePixelRatio=lambda: 1.5)
    s2 = SimpleNamespace(geometry=lambda: QRect(1280, 0, 1920, 1080),
                         devicePixelRatio=lambda: 1.0)
    monkeypatch.setattr(QApplication, 'screens', staticmethod(lambda: [s1, s2]))
    monkeypatch.setattr(QApplication, 'primaryScreen', staticmethod(lambda: s1))
    bounds = desktop_bounds()
    assert bounds is not None
    desktop_rect, cover_all = bounds
    assert cover_all is True and desktop_rect == QRect(0, 0, 3200, 1080), \
        f'混合 DPR 仍退回单屏: {desktop_rect}, {cover_all}'

    w = ScreenshotWidget(grab_desktop=False)
    try:
        # 模拟校准结果：局部 (0,0) 对应物理屏幕 (-1500, 0)，物理/逻辑倍率 1.5
        vx, vy = -1500, 0
        w._local_phys_origin = (float(vx), float(vy))
        w._local_phys_scale = (1.5, 1.5)
        w._local_to_img = (0.0, 0.0, 1.5, 1.5)
        w.resize(1600, 800)  # 2400x1200 物理像素 / 1.5
        w.screen_width, w.screen_height = 1600, 800
        w.full_screen = Image.new('RGB', (2400, 1200), (30, 30, 30))
        # 在物理 (-1300..-1100, 150..250)（图像 x=200..400）画品红块
        for y in range(150, 250):
            for x in range(200, 400):
                w.full_screen.putpixel((x, y), (220, 40, 200))

        # Win32 物理窗口矩形 → 局部逻辑矩形 → 图像裁剪框 应精确往返
        local = w._window_rects_local([(-1300, 150, -1100, 250)])[0]
        box = w.local_rect_to_image_box(QRect(local[0], local[1],
                                              local[2] - local[0], local[3] - local[1]))
        assert all(abs(a - b) <= 2 for a, b in
                   zip(box, (200, 150, 400, 250))), f'往返裁剪框偏差: {box}'
        crop_center = w.full_screen.crop(box).getpixel((50, 50))
        assert crop_center == (220, 40, 200), f'裁剪没落到物理目标位置: {crop_center}'

        # 副屏物理工作区 (-1500..0, 0..1020) 应映射为局部 (0,0,1000,680)
        w._phys_monitors_cache = [
            {'name': 'sec', 'rect': (-1500, 0, 0, 1080), 'work': (-1500, 0, 0, 1020)},
            {'name': 'pri', 'rect': (0, 0, 1800, 1200), 'work': (0, 0, 1800, 1140)},
        ]
        area = w._local_screen_area(QRect(450, 250, 30, 20))  # 中心物理约 (-802, 390) 在副屏
        assert abs(area.left() - 0) <= 1 and abs(area.top() - 0) <= 1
        assert abs(area.width() - 1000) <= 1 and abs(area.height() - 680) <= 1
    finally:
        w.close()
        w.deleteLater()


def test_complex_background_blur_underlay_and_solid_fast_path(qapp):
    """花纹/双色背景触发模糊+薄雾融合保留局部色调变化；纯色背景保持原色矩形覆盖"""
    from PIL import Image
    from PyQt5.QtGui import QImage, QPainter
    from managers import result_render as rr
    from managers.text_block import TextBlock

    solid = Image.new('RGB', (140, 90), (255, 255, 255))
    assert rr.is_complex_background(solid, QRect(20, 20, 90, 26), (255, 255, 255)) is False

    # 左红右蓝的高对比底纹：外扩环带跨两种色，平均色差远超阈值
    busy = Image.new('RGB', (160, 100), (200, 40, 40))
    px = busy.load()
    for y in range(100):
        for x in range(80, 160):
            px[x, y] = (40, 40, 200)
    assert rr.is_complex_background(busy, QRect(20, 30, 120, 30), (125, 40, 125)) is True

    canvas = QImage(160, 100, QImage.Format_RGB32)
    # 把原图画到画布上模拟未抹掉的原始底图
    from managers import result_render
    pixmap = result_render.pil_to_qpixmap(busy, dpr=1.0)
    p0 = QPainter(canvas)
    p0.drawPixmap(0, 0, pixmap)
    p0.end()

    block = TextBlock('red blue text', 20, 30, 120, 30)
    painter = QPainter(canvas)
    painted = rr.paint_blocks(
        painter, busy, [block], ['覆盖后的译文'], QPoint(0, 0),
        rr.MODE_TRANSLATED, scale=1.0)
    painter.end()
    assert painted and len(painted) == 1
    cover = painted[0]
    # 覆盖区域左半（偏红）与右半（偏蓝）仍存在色调差异 → 模糊底保留了局部颜色走向，
    # 若还是整块纯色矩形贴底，左右背景色会完全一致
    left_rb = sum(canvas.pixelColor(x, cover.top() + 4).red()
                  - canvas.pixelColor(x, cover.top() + 4).blue()
                  for x in range(cover.left() + 4, cover.left() + 20))
    right_rb = sum(canvas.pixelColor(x, cover.top() + 4).red()
                   - canvas.pixelColor(x, cover.top() + 4).blue()
                   for x in range(cover.right() - 20, cover.right() - 4))
    assert left_rb > right_rb + 30, \
        f'复杂背景覆盖退化成整块纯色，左右色调差消失: {left_rb} vs {right_rb}'

    # 非 QPainter 记录型画布在复杂背景下走 drawRect 回退也不报错
    from test_features import _RecordingPainter
    from PyQt5.QtGui import QFont
    rec = _RecordingPainter(QFont())
    out = rr.paint_blocks(rec, busy, [block], ['译文测试'], QPoint(0, 0),
                          rr.MODE_TRANSLATED, scale=1.0)
    assert out and rec.rects, '记录型画布回退应仍画出覆盖矩形'
