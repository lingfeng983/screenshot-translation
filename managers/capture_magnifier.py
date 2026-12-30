#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
框选辅助：放大镜与屏幕取色

纯绘制函数，不持有窗口。放大镜从「冻结的整屏抓拍」取一小块放大显示，
所以放大出来的始终是那一帧静止画面，不会跟着实时桌面动。取色同样读
PIL 抓拍图（物理像素），坐标按抓取倍率换算，高分屏下不会取错点。
"""

from PyQt5.QtCore import QRect, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen

from .result_render import pil_to_qpixmap

# 取样边长与放大倍数（逻辑像素）
SAMPLE_EDGE = 16
ZOOM = 7
BOX_SIZE = SAMPLE_EDGE * ZOOM
INFO_HEIGHT = 20
_BG = QColor(30, 36, 48, 238)
_FG = QColor('#e8e8e8')
_CROSS = QColor(255, 59, 48, 200)


def pixel_at(source, x, y, scale=1.0):
    """
    取冻结抓拍图上某点的颜色

    Args:
        source (PIL.Image.Image): 整屏冻结抓拍（物理像素）
        x (float): 遮罩局部逻辑 x
        y (float): 遮罩局部逻辑 y
        scale (float): 逻辑 → 物理像素倍率

    Returns:
        tuple[int, int, int] or None: (r, g, b)
    """
    if source is None:
        return None
    px = int(x * scale)
    py = int(y * scale)
    if px < 0 or py < 0 or px >= source.width or py >= source.height:
        return None
    try:
        # 常见模式直接读单像素：convert('RGB') 会把整张冻结桌面（4K 上约
        # 25MB）复制一遍，而放大镜每次 mouseMove 都要重绘，逐帧全图深拷贝
        # 实测约 9ms。少见模式（CMYK/YCbCr…）没有直接的 RGB 语义，仍转换
        # 后取值，保证下游拿到的永远是 3 通道。
        if source.mode in ('RGB', 'RGBA', 'L', 'P', '1', 'I', 'I;16', 'F', 'LA'):
            rgb = source.getpixel((px, py))
        else:
            rgb = source.convert('RGB').getpixel((px, py))
        if isinstance(rgb, int):
            if source.mode == 'P':
                palette = source.getpalette()
                index = rgb * 3
                if palette and index + 2 < len(palette):
                    return tuple(palette[index:index + 3])
            return (rgb, rgb, rgb)
        values = tuple(rgb[:3])
        if len(values) < 3:
            # LA 等带 alpha 的双通道：按灰度还原，别让 color_hex/rgb[2] 崩
            values = (values[0],) * 3 if values else (0, 0, 0)
        return values
    except Exception:
        return None


def color_hex(rgb):
    """(r,g,b) → '#RRGGBB'；无颜色时返回空串"""
    if not rgb:
        return ''
    return '#%02x%02x%02x' % tuple(max(0, min(255, int(v))) for v in rgb)


def draw_magnifier(painter, pos, source, scale, screen_rect,
                   sample_edge=SAMPLE_EDGE, zoom=ZOOM, origin=(0, 0)):
    """
    在光标附近画放大镜（含十字线与屏幕物理坐标/RGB 信息条）

    按固定物理像素块取样、按整数逻辑像素倍率放大：DPI≠100% 时每个物理
    像素占的逻辑宽度完全一致，不会出现像素格宽窄不一。

    Args:
        painter (QPainter): 遮罩画布
        pos (QPoint): 光标位置（遮罩局部逻辑坐标）
        source (PIL.Image.Image): 整屏冻结抓拍（物理像素）
        scale (float): 逻辑 → 物理像素倍率
        screen_rect (QRect): 遮罩可用范围，用于夹取放大镜位置
        sample_edge (int): 取样边长（物理像素个数）
        zoom (int): 每个物理像素放大的逻辑像素边长（取整保证像素格均匀）
        origin: 整屏抓拍左上角对应的屏幕物理坐标（多屏负原点时换算用）

    Returns:
        QRect or None: 本次绘制占用的矩形，供调用方做局部 update
    """
    if source is None or not painter.isActive():
        return None
    phys_edge = max(4, int(sample_edge))
    cell = max(1, int(round(zoom)))
    size = phys_edge * cell
    # 以光标物理像素为中心取 phys_edge × phys_edge 的物理像素块
    scale = scale or 1.0
    cx_px, cy_px = int(pos.x() * scale), int(pos.y() * scale)
    half_px = phys_edge // 2
    sx = max(0, min(cx_px - half_px, max(0, source.width - phys_edge)))
    sy = max(0, min(cy_px - half_px, max(0, source.height - phys_edge)))
    sw = sh = phys_edge
    # 夹取后若贴边，中心光标对应的像素位置可能偏离框中心，十字线改画中心近似

    patch = source.crop((sx, sy, sx + sw, sy + sh))
    tile = pil_to_qpixmap(patch)
    if tile is None:
        return None

    # 位置：默认右上，越界时翻到另一侧
    bx = pos.x() + 18
    by = pos.y() - size - INFO_HEIGHT - 18
    if bx + size > screen_rect.right() - 4:
        bx = pos.x() - size - 18
    if by < screen_rect.top() + 4:
        by = pos.y() + 18
    bx = max(screen_rect.left() + 4,
             min(bx, screen_rect.right() - size - 4))
    by = max(screen_rect.top() + 4,
             min(by, screen_rect.bottom() - size - INFO_HEIGHT - 4))
    box = QRect(int(bx), int(by), size, size)
    info = QRect(box.left(), box.bottom(), size, INFO_HEIGHT)
    total = QRect(box.x(), box.y(), size, size + INFO_HEIGHT).adjusted(-2, -2, 2, 2)

    painter.save()
    try:
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(_BG)
        painter.drawRect(QRect(total.x(), total.y(), total.width(), total.height()))
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        painter.drawPixmap(QRectF(box), tile, QRectF(tile.rect()))

        # 中心十字线：标出当前取色点
        cx, cy = box.center().x(), box.center().y()
        painter.setPen(QPen(_CROSS, 1))
        painter.drawLine(cx, box.top(), cx, box.bottom())
        painter.drawLine(box.left(), cy, box.right(), cy)
        painter.setPen(QPen(_FG, 1))
        painter.drawRect(box.adjusted(0, 0, -1, -1))

        rgb = pixel_at(source, pos.x(), pos.y(), scale)
        # 显示屏幕物理像素坐标（用户拿去对设计稿/游戏坐标时直接可用）
        screen_x = cx_px + (origin[0] if origin else 0)
        screen_y = cy_px + (origin[1] if origin else 0)
        text = f"{screen_x}, {screen_y}"
        if rgb:
            text = f"{text}  {color_hex(rgb)}  {rgb[0]},{rgb[1]},{rgb[2]}"
        painter.setPen(QPen(_FG))
        painter.drawText(info.adjusted(5, 0, -5, 0),
                         Qt.AlignLeft | Qt.AlignVCenter, text)
    finally:
        painter.restore()
    return total
