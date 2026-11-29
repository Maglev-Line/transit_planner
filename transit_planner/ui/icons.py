# -*- coding: utf-8 -*-
"""SVG 图标资源（`assets/icons`）。

界面不再使用 emoji 字形（各平台字体支持不一致，PDF 嵌入时还会缺字）：
- 按钮/控件：`icon()` 返回 QIcon，`icon_pixmap()` 返回 QPixmap（自绘用）
- 富文本：`icon_html()` 返回 `<img>` 片段（QLabel 等支持）
- PDF：`icon_png()` 返回渲染好的 PNG 路径，供 reportlab 嵌入

单色图标（`stroke="currentColor"`）会按传入颜色着色（Qt 的 SVG 渲染器不支持
currentColor，会退化成黑色）；渲染结果按 (图标, 尺寸, 颜色) 缓存在临时目录。
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt, QUrl
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

DEFAULT_COLOR = "#3d3d3d"


def icon_dir() -> Path:
    """图标目录：源码运行用仓库内 assets/icons，打包后取 _MEIPASS 内的一份。"""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "assets" / "icons"
    return Path(__file__).resolve().parents[2] / "assets" / "icons"


def icon_file(name: str) -> Path | None:
    path = icon_dir() / f"{name}.svg"
    return path if path.is_file() else None


@lru_cache(maxsize=256)
def _render_png(name: str, size: int, color: str) -> str | None:
    """把 SVG 渲染成 size×size 的 PNG（缓存到临时目录），返回 PNG 绝对路径。"""
    src = icon_file(name)
    if src is None:
        return None
    svg = src.read_text(encoding="utf-8")
    if color:
        svg = svg.replace("currentColor", color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        return None
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    digest = hashlib.md5(color.encode("utf-8")).hexdigest()[:8] if color else "plain"
    out_dir = Path(tempfile.gettempdir()) / "transit_planner_icons"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}_{size}_{digest}.png"
    if not out.exists():
        image.save(str(out))
    return str(out)


def icon(name: str, size: int = 16, color: str = DEFAULT_COLOR) -> QIcon:
    """按钮等控件用的 QIcon（图标缺失时返回空图标）。"""
    png = _render_png(name, size, color)
    return QIcon(png) if png else QIcon()


def icon_pixmap(name: str, size: int = 16, color: str = DEFAULT_COLOR) -> QPixmap:
    """自绘（QPainter）用的 QPixmap。"""
    png = _render_png(name, size, color)
    return QPixmap(png) if png else QPixmap()


def icon_png(name: str, size: int = 16, color: str = DEFAULT_COLOR) -> str | None:
    """渲染好的 PNG 路径（供 reportlab 等非 Qt 渲染场景嵌入）。"""
    return _render_png(name, size, color)


def icon_html(name: str, size: int = 13, color: str = DEFAULT_COLOR) -> str:
    """富文本内联图标（QLabel 的 <img>），图标缺失时返回空串。"""
    png = _render_png(name, size, color)
    if not png:
        return ""
    return f'<img src="{QUrl.fromLocalFile(png).toString()}" width="{size}" height="{size}">'
