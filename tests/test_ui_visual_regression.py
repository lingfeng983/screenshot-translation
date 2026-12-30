#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UI 视觉回归（CI 可跑）

由 scratch/visual_check.py 升级而来：原来只把各页面/各状态离屏渲染成 PNG 供人
工逐张看，改动一旦漏看就没人发现；这里把"能渲染 + 关键结构还在"变成断言，
每次提交都会跑。

为什么不逐像素比对：主题、字体、缩放倍率的差异会让像素级断言天天红，
最后只能被整体跳过。这里断言的是状态机与可见结构（工具条在不在、失败态
能不能操作、设置页分了几页……），像素只做"不是空白图"的兜底检查。

需要看图时设 ST_VISUAL_SHOTS=1，PNG 仍写到 scratch/shots/（该目录已被 git 忽略）。
"""

import os

import pytest

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QMouseEvent, QPixmap
from PyQt5.QtWidgets import QScrollArea, QTabWidget

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS_DIR = os.path.join(REPO_ROOT, 'scratch', 'shots')
SAVE_SHOTS = os.environ.get('ST_VISUAL_SHOTS') == '1'

PAGE = (640, 400)


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """配置/缓存/日志/埋点全部指向临时目录，别让渲染用例碰真实数据"""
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


def grab(widget, name):
    """渲染并做兜底检查：非空、尺寸为正、不是纯色空白图"""
    pixmap = widget.grab()
    assert not pixmap.isNull(), f"{name} 渲染失败"
    assert pixmap.width() > 0 and pixmap.height() > 0, f"{name} 尺寸异常"

    image = pixmap.toImage()
    step_x = max(1, image.width() // 24)
    step_y = max(1, image.height() // 24)
    colors = {image.pixel(x, y)
              for x in range(0, image.width(), step_x)
              for y in range(0, image.height(), step_y)}
    assert len(colors) >= 2, f"{name} 渲染成了纯色空白图"

    if SAVE_SHOTS:
        os.makedirs(SHOTS_DIR, exist_ok=True)
        pixmap.save(os.path.join(SHOTS_DIR, f'{name}.png'), 'PNG')
    return pixmap


def send_mouse(widget, kind, pos, buttons=Qt.LeftButton):
    """直接派发鼠标事件（未显示窗口上 QTest.mouseMove 不保证送达）"""
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(pos), button, buttons, Qt.NoModifier)
    if kind == QEvent.MouseButtonPress:
        widget.mousePressEvent(event)
    elif kind == QEvent.MouseMove:
        widget.mouseMoveEvent(event)
    elif kind == QEvent.MouseButtonRelease:
        widget.mouseReleaseEvent(event)
    else:
        widget.leaveEvent(event)


def make_overlay(capture_only=True, page=PAGE):
    """搭一个遮罩，底图左白右深，便于看出选区取景是否正确"""
    from PIL import Image, ImageDraw

    from managers import result_render
    from managers.screenshot import ScreenshotWidget

    widget = ScreenshotWidget(capture_only=capture_only, grab_desktop=False)
    image = Image.new('RGB', page, 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((page[0] // 2, 0, page[0] - 1, page[1] - 1), fill=(28, 44, 66))
    for x in range(20, page[0], 40):
        draw.line((x, 0, x, page[1]), fill=(200, 210, 225))
    for y in range(20, page[1], 40):
        draw.line((0, y, page[0], y), fill=(200, 210, 225))
    draw.rectangle((60, 60, 260, 180), outline=(220, 60, 60), width=3)
    widget.full_screen = image
    # 构造时已经抓过一次真实桌面并缓存成冻结底图；不覆盖的话渲染出来的
    # 背景是本机桌面（会把壁纸带进文档截图里），选区却用合成图，两者对不上
    widget._frozen_pixmap = result_render.pil_to_qpixmap(image, dpr=1.0)
    widget._grab_scale = 1.0
    widget._grab_scale_y = 1.0
    widget.screen_width, widget.screen_height = page
    widget._desktop_rect = QRect(0, 0, *page)
    widget._snap_threshold = 0
    widget.resize(*page)
    return widget


# ---------------------------------------------------------------- 遮罩各状态


def test_overlay_idle_and_selecting_render(qapp):
    """未框选与框选中两个状态都能渲染，且选区状态正确"""
    widget = make_overlay()
    widget.begin = QPoint(0, 0)
    widget.end = QPoint(0, 0)
    widget.is_selecting = False
    widget.update()
    grab(widget, '01_overlay_idle')
    widget.close()

    widget = make_overlay()
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget.is_selecting = True
    widget._press_pos = QPoint(120, 80)
    widget.update()
    grab(widget, '02_overlay_selecting')
    assert widget.is_selecting is True
    widget.close()


def test_capture_edit_state_has_toolbar_and_selection(qapp):
    """仅截图确认选区后进入编辑态：编辑工具条在场、选区非空"""
    widget = make_overlay(capture_only=True)
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget._confirm_selection()
    widget.update()

    assert widget._capture_edit is True, "仅截图确认后应进入编辑态"
    assert widget._capture_toolbar is not None, "编辑态缺工具条"
    assert not widget._result_rect.isEmpty(), "编辑态选区为空"
    grab(widget, '03_overlay_result_edit')
    widget.close()


def test_annotation_and_resize_keep_state_consistent(qapp):
    """画标注、悬浮边线、拖动缩放后状态仍然自洽"""
    widget = make_overlay(capture_only=True)
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget._confirm_selection()

    widget._capture_set_tool('rect')
    editor = widget._capture_editor
    editor.mouse_press(QPointF(160, 120), Qt.LeftButton)
    editor.mouse_move(QPointF(300, 200))
    editor.mouse_release(QPointF(300, 200), Qt.LeftButton)
    widget.update()
    assert len(editor.shapes) == 1, "标注没有落进编辑器的图元列表"
    grab(widget, '06_edit_with_annotation')

    right = widget._result_rect.right()
    center_y = widget._result_rect.center().y()
    send_mouse(widget, QEvent.MouseButtonPress, QPoint(right, center_y))
    send_mouse(widget, QEvent.MouseMove, QPoint(right + 60, center_y))
    grab(widget, '08_resize_dragging')
    send_mouse(widget, QEvent.MouseButtonRelease,
               QPoint(right + 60, center_y), Qt.NoButton)
    widget.update()
    assert widget._result_rect.width() > 300, "拖动右边后选区没有变宽"
    grab(widget, '09_after_resize')
    widget.close()


def test_translate_result_state_renders_with_grouped_toolbar(qapp):
    """翻译结果态：结果工具条在场，文本/图片两个分组标题都在"""
    widget = make_overlay(capture_only=False)
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget._confirm_selection()
    crop = widget.full_screen.crop((120, 80, 420, 260)).copy()
    widget.show_result({
        'original_text': 'Hello world', 'translated_text': '你好，世界',
        'blocks': [], 'block_texts': [],
        'image': crop,
        'region': QRect(120, 80, 300, 180),
        'languages': [], 'target_lang': 'zh',
        'request_id': widget._request_id, 'error': None,
    })
    widget.update()

    assert widget.has_result() is True
    toolbar = widget._toolbar
    assert toolbar is not None, "结果态缺工具条"
    assert toolbar._text_caption is not None and toolbar._image_caption is not None, \
        "结果工具条缺分组小标题"
    grab(widget, '10_translate_result')
    widget.close()


def test_failure_state_is_actionable(qapp):
    """失败态必须留下可操作入口：失败操作条在场，且按现场能力启用按钮"""
    widget = make_overlay(capture_only=False)
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget._confirm_selection()
    widget.show_failure('识别失败：网络不可用',
                        diagnosis='接口：edge_free · 未降级',
                        original_text='Hello world')
    widget.update()

    toolbar = widget._failure_toolbar
    assert toolbar is not None, "失败态没有操作条（用户只能干看着）"
    assert not toolbar.isHidden(), "失败态操作条被隐藏了"
    assert widget._error_title == '处理失败'
    assert widget._diagnosis, "失败态缺诊断行"

    # 几何断言：失败卡片不得与失败操作条重叠（含贴近屏幕下沿向上翻转的场景）
    from PyQt5.QtGui import QPainter
    from managers import result_render

    anchor, title, body, footer = widget._error_card()
    width = min(result_render.CARD_MAX_WIDTH,
                max(280, anchor.width() if anchor else 280))
    tmp_pixmap = QPixmap(16, 16)
    measure_painter = QPainter(tmp_pixmap)
    size, _lines = result_render.card_content_size(
        measure_painter, body, title, footer, width)
    measure_painter.end()

    expected = widget._avoid_toolbar_overlap(
        result_render.card_geometry(
            widget._card_anchor(anchor), widget.rect(), size))
    assert not expected.intersects(toolbar.geometry()), \
        f"失败卡片与失败工具条重叠: {expected} vs {toolbar.geometry()}"

    # 把选区压到屏幕最底部，强制工具条和卡片都触发向上翻转，再算一次
    widget._result_rect = QRect(60, widget.height() - 90, 300, 80)
    widget._show_toolbar()
    flipped = widget._avoid_toolbar_overlap(
        result_render.card_geometry(
            widget._card_anchor(widget._result_rect), widget.rect(), size))
    assert not flipped.intersects(toolbar.geometry()), \
        f"翻转后失败卡片仍与工具条重叠: {flipped} vs {toolbar.geometry()}"

    grab(widget, '11_error_state')
    widget.close()


def test_loading_state_shows_stage(qapp):
    """加载态区分识别/翻译两个阶段"""
    widget = make_overlay(capture_only=False)
    widget.begin = QPoint(120, 80)
    widget.end = QPoint(420, 260)
    widget._confirm_selection()
    widget.set_result_busy(True)
    widget.set_loading_stage('translate')
    for _ in range(4):
        widget._tick_loading_spinner()
    widget.update()

    assert widget._loading_stage == 'translate'
    grab(widget, '12_loading_state')
    widget.close()


# ---------------------------------------------------------------- 工具条


def test_toolbars_render_and_stay_reversible(qapp):
    """编辑工具条与结果工具条都能渲染；窄宽度精简后必须能恢复"""
    from managers.capture_toolbar import CaptureToolbar
    from managers.overlay_toolbar import OverlayToolbar

    host = make_overlay()
    capture_toolbar = CaptureToolbar(host)
    capture_toolbar.show()
    grab(capture_toolbar, '20_capture_toolbar')
    capture_toolbar.close()

    overlay_toolbar = OverlayToolbar(host, [('zh', '中文'), ('en', 'English')])
    overlay_toolbar.show()
    grab(overlay_toolbar, '21_overlay_toolbar')

    full = overlay_toolbar.preferred_width()
    narrow = overlay_toolbar.fit_width(1)
    assert narrow < full, "极窄宽度下没有精简按钮"
    assert overlay_toolbar.fit_width(full) == full, "回到宽选区后按钮没恢复"
    overlay_toolbar.close()
    host.close()


# ---------------------------------------------------------------- 独立窗口


def test_pin_window_renders(qapp):
    """钉住窗口三种悬浮状态都能渲染"""
    from PyQt5.QtGui import QColor, QPainter

    from managers.pin_window import PinWindow

    pixmap = QPixmap(240, 160)
    pixmap.fill(Qt.white)
    painter = QPainter(pixmap)
    painter.fillRect(0, 0, 120, 160, QColor(28, 44, 66))
    painter.end()

    pin = PinWindow(pixmap)
    pin.show()
    qapp.processEvents()
    grab(pin, '30_pin_normal')
    pin._update_edge_hover(QPoint(1, 80))
    grab(pin, '31_pin_edge_hover')
    pin._update_edge_hover(QPoint(120, 80))
    grab(pin, '32_pin_center')
    pin.close()


def test_scroll_result_window_fits(qapp):
    """长截图结果窗：适合窗口缩放与 100% 切换"""
    from PyQt5.QtGui import QColor, QPainter

    from managers import scroll_result

    pixmap = QPixmap(400, 2000)
    pixmap.fill(Qt.white)
    painter = QPainter(pixmap)
    for i in range(0, 2000, 100):
        painter.fillRect(0, i, 400, 50, QColor(28 + (i // 10) % 60, 44, 66))
    painter.end()

    window = scroll_result.LongCaptureResultWindow(pixmap)
    window.resize(520, 460)
    window.show()
    qapp.processEvents()
    window._fit_to_window()
    qapp.processEvents()
    assert 0 < window._zoom <= 1.0, f"适合窗口缩放异常: {window._zoom}"
    grab(window, '40_scroll_normal')

    window._set_zoom(1.0)
    qapp.processEvents()
    assert abs(window._zoom - 1.0) < 1e-6
    grab(window, '42_scroll_100')
    window.close()


# ---------------------------------------------------------------- 页面


def _main_app_skeleton(qapp):
    """只搭管理器骨架的 MainApp（不碰托盘与全局热键）"""
    from config import ConfigManager
    from main import MainApp
    from managers.ocr import OCRManager
    from managers.translation import TranslationManager

    app = MainApp()
    app.app = qapp
    app.config_manager = ConfigManager()
    app.ocr_manager = OCRManager(app.config_manager)
    app.translation_manager = TranslationManager(app.config_manager)
    app.hotkey_manager = None
    return app


def test_settings_window_renders_every_tab(qapp):
    """设置页四页都能渲染，每页都有滚动区"""
    from main import ConfigWindow

    main_app = _main_app_skeleton(qapp)
    window = ConfigWindow(main_app)
    window.show()
    qapp.processEvents()

    tabs = window.findChild(QTabWidget)
    assert tabs is not None, "设置页没有分页"
    assert tabs.count() == 4, f"标签页数量异常: {tabs.count()}"
    grab(window, '50_config_window')

    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        qapp.processEvents()
        page = tabs.widget(index)
        assert page.findChild(QScrollArea) is not None, \
            f"{tabs.tabText(index)} 页缺滚动区"
        grab(page, f'5{index + 1}_settings_tab_{index}')

    window.close()
    main_app.config_window = None


def test_translate_window_renders(qapp):
    """文本翻译页：空态与已输入态都能渲染"""
    from managers.providers.base import TARGET_LANGUAGES
    from managers.translate_window import TranslateWindow

    class _FakeConfig:
        def get_target_lang(self):
            return 'zh'

    class _FakeManager:
        def get_target_languages(self):
            return TARGET_LANGUAGES

        def perform_translation(self, text, target_lang=None, **kwargs):
            return '你好，世界'

    class _FakeApp:
        config_manager = _FakeConfig()
        translation_manager = _FakeManager()

    window = TranslateWindow(_FakeApp())
    window.show()
    qapp.processEvents()
    grab(window, '60_translate_window')

    for name in ('source_edit', 'input_edit', 'text_edit'):
        if hasattr(window, name):
            getattr(window, name).setPlainText('Hello world, this is a test.')
            break
    qapp.processEvents()
    grab(window, '61_translate_window_input')
    window.close()


def test_onboarding_dialog_renders_every_step(qapp):
    """新手引导三屏都能渲染，且每屏文案非空"""
    from config import ConfigManager
    from managers.onboarding import OnboardingDialog

    dialog = OnboardingDialog(ConfigManager())
    dialog.show()
    qapp.processEvents()
    try:
        for index in range(dialog.step_count):
            dialog._index = index
            dialog._render()
            qapp.processEvents()
            assert dialog.body_label.text().strip(), f"第 {index + 1} 屏没有正文"
            grab(dialog, f'7{index}_onboarding_step_{index + 1}')
    finally:
        dialog.close()

