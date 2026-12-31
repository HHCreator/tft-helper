"""自己画的小部件：英雄头像格子、装备小图标、一排头像、站位棋盘、复制阵容代码按钮、段位选择。"""

from __future__ import annotations

import math
from typing import Collection, Iterable, Mapping, Sequence

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QHelpEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QLayout, QLayoutItem, QMenu, QPushButton, QSizePolicy, QToolTip, QWidget

from tft_helper import advisor
from tft_helper.data import ranks as rank_filter
from tft_helper.data.snapshot import Snapshot
from tft_helper.ui.icons import IconCache
from tft_helper.ui.theme import DIM, FONT_FAMILIES, GOOD, STAR, TEXT, TIER_COLORS, cost_color, e

LOCK_FILL = QColor("#2c3170")
LOCK_RING = QColor("#9aa6ff")


def unit_tooltip(snap: Snapshot, unit_id: str, *, star: int = 0) -> str:
    unit = snap.units.get(unit_id)
    if unit is None:
        return snap.name(unit_id)
    traits = "、".join(snap.name(t) for t in unit.traits)
    lines = [f"<b>{unit.name}</b>　{unit.cost} 费" + (f"　{traits}" if traits else "")]
    if star >= 3:
        lines.append("这个阵容常追三星")
    if unit.unlockable:
        lines.append(f"<span style='color:#aab4ff'>要先解锁才会出现在商店：</span>{advisor.unlock_text(snap, unit_id)}")
    return "<br>".join(lines)


def _font(px: float, *, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies([f.strip().strip('"') for f in FONT_FAMILIES.split(",")])
    font.setPixelSize(max(1, round(px)))
    font.setBold(bold)
    return font


def draw_lock(p: QPainter, center: QPointF, radius: float) -> None:
    """解锁英雄的小标记：深蓝圆点里一把白色小锁（MetaTFT 网页也是在头像左上角放一个圆形锁标）。"""
    p.save()
    p.setPen(QPen(LOCK_RING, max(1.0, radius / 5)))
    p.setBrush(LOCK_FILL)
    p.drawEllipse(center, radius, radius)
    r = radius
    body = QRectF(center.x() - r * 0.45, center.y() - r * 0.05, r * 0.9, r * 0.65)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(body, r * 0.12, r * 0.12)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor("#ffffff"), max(1.0, r * 0.18)))
    shackle = QRectF(center.x() - r * 0.28, center.y() - r * 0.5, r * 0.56, r * 0.75)
    p.drawArc(shackle, 0, 180 * 16)
    p.restore()


def draw_stars(p: QPainter, center_x: float, top: float, count: int, size: float) -> None:
    """头像上方的 ★★★（常追三星）。"""
    if count <= 0:
        return
    p.save()
    p.setFont(_font(size, bold=True))
    text = "★" * count
    fm = QFontMetrics(p.font())
    w = fm.horizontalAdvance(text) + 4
    h = fm.height()
    rect = QRectF(center_x - w / 2, top, w, h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(10, 12, 20, 200))
    p.drawRoundedRect(rect, h / 2, h / 2)
    p.setPen(QColor(STAR))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()


def draw_portrait(p: QPainter, path: QPainterPath, rect: QRectF, icons: IconCache, snap: Snapshot, unit_id: str) -> None:
    """在 path（圆角方块或六边形）里画头像；没下载到时画深色底 + 名字首字。"""
    pm = icons.pixmap(unit_id)
    p.save()
    p.setClipPath(path)
    if pm is not None and not pm.isNull():
        p.drawPixmap(rect.toAlignedRect(), pm)
    else:
        p.fillPath(path, QColor(40, 46, 62))
        p.setPen(QColor(TEXT))
        p.setFont(_font(rect.height() * 0.42, bold=True))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, snap.short_name(unit_id)[:1])
    p.restore()


def draw_badge(p: QPainter, rect: QRectF, text: str, color: str) -> None:
    """头像角上的小方块，深色的字。"""
    path = QPainterPath()
    path.addRoundedRect(rect, rect.height() * 0.2, rect.height() * 0.2)
    p.save()
    p.fillPath(path, QColor(color))
    p.setPen(QColor("#11151f"))
    p.setFont(_font(rect.height() * 0.78, bold=True))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()


def draw_tier(p: QPainter, rect: QRectF, tier: str) -> None:
    """档位小方块：和海克斯、阵容榜的档位同一套颜色。"""
    draw_badge(p, rect, tier or "?", TIER_COLORS.get(tier, DIM))


def draw_framed_portrait(p: QPainter, rect: QRectF, icons: IconCache, snap: Snapshot, unit_id: str, *,
                         tier: str = "", radius: float = 4, border: float = 2) -> None:
    """方头像，费用颜色的边框；tier 是右下角的档位小方块（适不适合带某件装备）。"""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    draw_portrait(p, path, rect, icons, snap, unit_id)
    p.save()
    p.setPen(QPen(QColor(cost_color(snap.unit_cost(unit_id))), border))
    p.setBrush(Qt.BrushStyle.NoBrush)
    half = border / 2
    p.drawRoundedRect(rect.adjusted(half, half, -half, -half), radius, radius)
    p.restore()
    if tier:
        side = max(10.0, rect.height() * 0.42)
        draw_tier(p, QRectF(rect.right() - side + 1, rect.bottom() - side + 1, side, side), tier)


# ---------------------------------------------------------------------------
# 一个英雄：头像（费用颜色的边框）+ 名字，★★★ 和解锁标记画在头像上
# ---------------------------------------------------------------------------

class UnitTile(QWidget):
    ICON = 32
    WIDTH = 40
    STAR_PAD = 4     # 头像上方留给 ★ 的空间（★ 会压住头像上沿一点）
    NAME_PX = 10
    HEIGHT = STAR_PAD + ICON + 3 + NAME_PX + 4

    def __init__(self, icons: IconCache, snap: Snapshot, unit_id: str, *, star: int = 0, carry: bool = False,
                 tier: str = "", caption: str = "", tip: str = "") -> None:
        """tier：头像右下角的档位（适不适合带某件装备）；caption：名字下面再写一行小字；tip：悬停说明最后加一行。"""
        super().__init__()
        self.icons = icons
        self.snap = snap
        self.unit_id = unit_id
        self.star = star
        self.carry = carry
        self.tier = tier
        self.caption = caption
        self.setFixedSize(self.WIDTH, self.HEIGHT + (self.NAME_PX + 3 if caption else 0))
        self.setToolTip(unit_tooltip(snap, unit_id, star=star) + (f"<br>{e(tip)}" if tip else ""))
        icons.changed.connect(self._icons_changed)

    @property
    def unlockable(self) -> bool:
        unit = self.snap.units.get(self.unit_id)
        return bool(unit and unit.unlockable)

    def _icons_changed(self) -> None:
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        x = (self.width() - self.ICON) / 2
        rect = QRectF(x, self.STAR_PAD, self.ICON, self.ICON)
        draw_framed_portrait(p, rect, self.icons, self.snap, self.unit_id, tier=self.tier)
        if self.star >= 3:
            draw_stars(p, self.width() / 2, 0, 3, 8)
        if self.unlockable:
            draw_lock(p, QPointF(rect.left() + 3, rect.top() + 4), 6)
        p.setFont(_font(self.NAME_PX, bold=self.carry))
        p.setPen(QColor("#ffd9b8") if self.carry else QColor(TEXT))
        fm = QFontMetrics(p.font())
        name = fm.elidedText(self.snap.short_name(self.unit_id), Qt.TextElideMode.ElideRight, self.width())
        under = QRectF(0, rect.bottom() + 2, self.width(), self.NAME_PX + 4)
        p.drawText(under, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, name)
        if self.caption:
            p.setFont(_font(self.NAME_PX))
            p.setPen(QColor(GOOD))
            p.drawText(under.translated(0, self.NAME_PX + 3), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.caption)
        p.end()


# ---------------------------------------------------------------------------
# 一件装备：小图标；可选：下面两个合成用的散件、一行小字（前面可以带一个英雄小头像）
# ---------------------------------------------------------------------------

ITEM_BORDER = QColor("#6b7389")


def item_tooltip(snap: Snapshot, item_id: str, extra: Sequence[str] = ()) -> str:
    """装备的鼠标提示：名字、合成、说明，再加调用方给的几行（已经是 HTML）。"""
    item = snap.items.get(item_id)
    head = f"<b>{e(snap.name(item_id))}</b>"
    if item and len(item.composition) == 2:
        head += "　" + e(" + ".join(snap.name(c) for c in item.composition))
    lines = [head]
    if item and item.desc:
        desc = " ".join(item.desc.split())
        lines.append(f"<span style='color:{DIM}'>{e(desc[:119] + '…' if len(desc) > 120 else desc)}</span>")
    return "<br>".join(lines + list(extra))


def draw_item(p: QPainter, rect: QRectF, icons: IconCache, snap: Snapshot, item_id: str, *, radius: float = 4) -> None:
    """圆角方块里画装备图标；没下载到时画深色底 + 名字首字。"""
    pm = icons.item_pixmap(item_id)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(path)
    if pm is not None and not pm.isNull():
        p.drawPixmap(rect.toAlignedRect(), pm)
    else:
        p.fillPath(path, QColor(40, 46, 62))
        p.setPen(QColor(TEXT))
        p.setFont(_font(rect.height() * 0.45, bold=True))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, snap.name(item_id)[:1])
    p.restore()
    p.save()
    p.setPen(QPen(ITEM_BORDER, 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


class ItemTile(QWidget):
    """装备小图标。recipe=True 时下面画合成用的两个散件；caption 是图标下面的一行小字，
    holder 是放在这行小字前面的英雄小头像（如“最常带它的英雄”）。鼠标停上去看名字、合成和 tooltip_lines。"""

    CAPTION_PX = 10

    def __init__(
        self,
        icons: IconCache,
        snap: Snapshot,
        item_id: str,
        *,
        size: int = 26,
        recipe: bool = False,
        caption: str = "",
        caption_color: str = TEXT,
        holder: str = "",
        tooltip_lines: Sequence[str] = (),
        min_width: int = 0,
    ) -> None:
        super().__init__()
        self.icons = icons
        self.snap = snap
        self.item_id = item_id
        self.size = size
        item = snap.items.get(item_id)
        self.recipe = tuple(item.composition) if recipe and item and len(item.composition) == 2 else ()
        self.caption = caption
        self.caption_color = caption_color
        self.holder = holder
        self.part = round(size * 0.48)            # 散件图标的边长
        self.holder_size = self.CAPTION_PX + 6     # 小字前的英雄头像
        fm = QFontMetrics(_font(self.CAPTION_PX))
        text_w = fm.horizontalAdvance(caption) + (self.holder_size + 2 if holder else 0) if caption or holder else 0
        width = max(size + 2, 2 * self.part + 4 if self.recipe else 0, text_w + 2, min_width)
        height = size + (2 + self.part if self.recipe else 0) + (2 + self.holder_size if caption or holder else 0) + 1
        self.setFixedSize(width, height)
        self.setToolTip(item_tooltip(snap, item_id, tooltip_lines))
        icons.changed.connect(self._icons_changed)

    def _icons_changed(self) -> None:
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w = self.width()
        rect = QRectF((w - self.size) / 2, 0, self.size, self.size)
        draw_item(p, rect, self.icons, self.snap, self.item_id)
        y = rect.bottom()
        if self.recipe:
            y += 2
            left = (w - 2 * self.part - 2) / 2
            for i, part in enumerate(self.recipe):
                draw_item(p, QRectF(left + i * (self.part + 2), y, self.part, self.part), self.icons, self.snap, part, radius=2)
            y += self.part
        if self.caption or self.holder:
            y += 2
            p.setFont(_font(self.CAPTION_PX))
            fm = QFontMetrics(p.font())
            text_w = fm.horizontalAdvance(self.caption)
            total = text_w + (self.holder_size + 2 if self.holder else 0)
            x = (w - total) / 2
            if self.holder:
                hs = self.holder_size
                box = QRectF(x, y, hs, hs)
                path = QPainterPath()
                path.addEllipse(box)
                draw_portrait(p, path, box, self.icons, self.snap, self.holder)
                p.setPen(QPen(QColor(cost_color(self.snap.unit_cost(self.holder))), 1.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(box.adjusted(0.5, 0.5, -0.5, -0.5))
                x += hs + 2
            if self.caption:
                p.setPen(QColor(self.caption_color))
                p.drawText(QRectF(x, y, text_w + 1, self.holder_size), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.caption)
        p.end()


class FlowLayout(QLayout):
    """从左往右排，放不下就换行（Qt 文档里的 Flow Layout 例子）。"""

    def __init__(self, parent: QWidget | None = None, spacing: int = 1, line_spacing: int = 2) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h = spacing
        self._v = line_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect: QRect, *, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = area.x(), area.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x > area.x() and x + hint.width() > area.right() + 1:
                x = area.x()
                y += line + self._v
                line = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            line = max(line, hint.height())
        return y + line - rect.y() + m.bottom()


class UnitStrip(QWidget):
    """一排英雄头像（放不下自动换行）。"""

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.tiles: list[UnitTile] = []
        self.flow = FlowLayout(self)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_units(self, snap: Snapshot, units: Sequence[str], *, stars: Iterable[str] = (), carries: Iterable[str] = (),
                  notes: Mapping[str, tuple[str, str]] | None = None) -> None:
        """notes：英雄 → (名字下面的小字, 悬停说明里加的一行)。"""
        for tile in self.tiles:
            self.flow.removeWidget(tile)
            tile.hide()
            tile.setParent(None)
            tile.deleteLater()
        stars, carries = set(stars), set(carries)
        notes = notes or {}
        self.tiles = [
            UnitTile(self.icons, snap, u, star=3 if u in stars else 0, carry=u in carries,
                     caption=notes.get(u, ("", ""))[0], tip=notes.get(u, ("", ""))[1]) for u in units
        ]
        for tile in self.tiles:
            self.flow.addWidget(tile)
        self.flow.invalidate()
        self.updateGeometry()

    def units(self) -> list[str]:
        return [t.unit_id for t in self.tiles]


class PortraitRow(QWidget):
    """一行小头像，没有名字（鼠标停上去看），比 UnitStrip 省地方。"""

    def __init__(self, icons: IconCache, snap: Snapshot, units: Sequence[str], *, size: int = 20, dimmed: Collection[str] = (), marked: Collection[str] = ()) -> None:
        """dimmed：这几个画得暗一些；marked：这几个右上角点个绿点。"""
        super().__init__()
        self.icons = icons
        self.snap = snap
        self.units = tuple(units)
        self.size = size
        self.dimmed, self.marked = frozenset(dimmed), frozenset(marked)
        self.setFixedSize(max(1, len(self.units) * (size + 2) - 2), size)
        self.setToolTip("、".join(snap.name(u) for u in self.units))
        icons.changed.connect(self._icons_changed)

    def _icons_changed(self) -> None:
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, unit in enumerate(self.units):
            rect = QRectF(i * (self.size + 2), 0, self.size, self.size)
            p.setOpacity(0.35 if unit in self.dimmed else 1.0)
            draw_framed_portrait(p, rect, self.icons, self.snap, unit, radius=3, border=1.5)
            if unit in self.marked:
                p.setPen(QPen(QColor("#10141c"), 1.2))
                p.setBrush(QColor(GOOD))
                p.drawEllipse(QRectF(rect.right() - 8.5, rect.top() + .5, 8, 8))
        p.end()


# ---------------------------------------------------------------------------
# 站位棋盘：4 排 × 7 格六边形，上面是第一排（靠近对手），和 MetaTFT 网页的站位图一样
# ---------------------------------------------------------------------------

class ItemStrip(QWidget):
    """一排装备小图标（放不下自动换行）。tiles 由调用方建好传进来。"""

    def __init__(self, spacing: int = 3) -> None:
        super().__init__()
        self.tiles: list[ItemTile] = []
        self.flow = FlowLayout(self, spacing=spacing, line_spacing=4)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_tiles(self, tiles: Sequence[ItemTile]) -> None:
        for tile in self.tiles:
            self.flow.removeWidget(tile)
            tile.hide()
            tile.setParent(None)
            tile.deleteLater()
        self.tiles = list(tiles)
        for tile in self.tiles:
            self.flow.addWidget(tile)
        self.flow.invalidate()
        self.updateGeometry()

    def items(self) -> list[str]:
        return [t.item_id for t in self.tiles]


class HexBoard(QWidget):
    MAX_RADIUS = 30.0

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.snap: Snapshot | None = None
        self.cells: dict[str, int] = {}
        self.stars: set[str] = set()
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMouseTracking(True)
        icons.changed.connect(self.update)

    def set_units(self, snap: Snapshot, cells: dict[str, int], stars: Iterable[str] = ()) -> None:
        self.snap = snap
        self.cells = dict(cells)
        self.stars = set(stars)
        self.update()

    # ---- 尺寸 ----
    def _radius(self, width: int) -> float:
        return min(self.MAX_RADIUS, width / (7.5 * math.sqrt(3)))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return math.ceil(6.5 * self._radius(width)) + 4

    def sizeHint(self) -> QSize:
        return QSize(360, self.heightForWidth(360))

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)
        want = self.heightForWidth(self.width())
        if self.minimumHeight() != want:
            self.setFixedHeight(want)

    def _geometry(self) -> tuple[float, float, float, float]:
        r = self._radius(self.width())
        w = math.sqrt(3) * r
        left = (self.width() - 7.5 * w) / 2
        return r, w, left, 2.0

    def center(self, cell: int) -> QPointF:
        r, w, left, top = self._geometry()
        row, col = advisor.cell_row_col(cell)
        offset = w / 2 if row % 2 == 1 else 0.0
        return QPointF(left + offset + col * w + w / 2, top + r + row * 1.5 * r)

    @staticmethod
    def hexagon(center: QPointF, radius: float) -> QPolygonF:
        return QPolygonF([
            QPointF(center.x() + radius * math.cos(math.radians(60 * i - 90)),
                    center.y() + radius * math.sin(math.radians(60 * i - 90)))
            for i in range(6)
        ])

    def unit_at(self, pos: QPointF) -> str | None:
        r = self._geometry()[0]
        for unit, cell in self.cells.items():
            if self.hexagon(self.center(cell), r).containsPoint(pos, Qt.FillRule.OddEvenFill):
                return unit
        return None

    # ---- 画 ----
    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = self._geometry()[0]
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.setBrush(QColor(255, 255, 255, 10))
        for cell in range(1, advisor.ROWS * advisor.COLS + 1):
            p.drawPolygon(self.hexagon(self.center(cell), r - 1.5))
        if self.snap is None:
            p.end()
            return
        for unit, cell in self.cells.items():
            center = self.center(cell)
            hexagon = self.hexagon(center, r - 1.5)
            path = QPainterPath()
            path.addPolygon(hexagon)
            path.closeSubpath()
            box = QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r)
            draw_portrait(p, path, box, self.icons, self.snap, unit)
            p.setPen(QPen(QColor(cost_color(self.snap.unit_cost(unit))), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(hexagon)
            # 名字：六边形下半部一条深色底
            p.setFont(_font(max(8.0, r * 0.36)))
            fm = QFontMetrics(p.font())
            name = fm.elidedText(self.snap.short_name(unit), Qt.TextElideMode.ElideRight, int(r * 1.6))
            band = QRectF(center.x() - r * 0.86, center.y() + r * 0.22, r * 1.72, fm.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(8, 10, 16, 190))
            p.drawRect(band)
            p.setPen(QColor(TEXT))
            p.drawText(band, Qt.AlignmentFlag.AlignCenter, name)
            if unit in self.stars:
                draw_stars(p, center.x(), center.y() - r * 0.98, 3, max(7.0, r * 0.28))
            unit_info = self.snap.units.get(unit)
            if unit_info and unit_info.unlockable:
                draw_lock(p, QPointF(center.x() - r * 0.6, center.y() - r * 0.42), max(5.0, r * 0.2))
        p.end()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and self.snap is not None:
            help_event = QHelpEvent(event)  # type: ignore[call-arg]
            unit = self.unit_at(QPointF(help_event.pos()))
            if unit:
                QToolTip.showText(help_event.globalPos(), unit_tooltip(self.snap, unit, star=3 if unit in self.stars else 0), self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)


# ---------------------------------------------------------------------------
# 复制阵容代码
# ---------------------------------------------------------------------------

class CopyCodeButton(QPushButton):
    """点一下把阵容代码放进剪贴板（进游戏后在阵容规划器里粘贴），按钮上提示“已复制”。"""

    copied = Signal(str)
    HINT = "复制阵容代码，进游戏后在阵容规划器（Team Planner）里粘贴，就能看到这套阵容"

    def __init__(self, text: str = "复制阵容代码") -> None:
        super().__init__(text)
        self.label = text
        self.code: str | None = None
        self.setToolTip(self.HINT)
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.setInterval(1500)
        self._reset.timeout.connect(lambda: self.setText(self.label))
        self.clicked.connect(self.copy)
        self.set_code(None)

    def set_code(self, code: str | None) -> None:
        self.code = code
        self.setEnabled(bool(code))
        self.setToolTip(f"{self.HINT}\n{code}" if code else "这套阵容没有可用的阵容代码")

    def copy(self) -> None:
        if not self.code:
            return
        QGuiApplication.clipboard().setText(self.code)
        self.setText("已复制 ✓")
        self._reset.start()
        self.copied.emit(self.code)


# ---------------------------------------------------------------------------
# 段位选择（和 MetaTFT 网页一样多选；常用的几档一键选）
# ---------------------------------------------------------------------------

class StickyMenu(QMenu):
    """勾选项点了不关菜单，可以连着勾几个；普通项照常点完就关。"""

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        action = self.actionAt(event.position().toPoint())
        if action is not None and action.isCheckable() and action.isEnabled():
            action.trigger()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class RankButton(QPushButton):
    ranks_changed = Signal(str)
    PRESETS = (
        ("铂金及以上（网页默认）", "PLATINUM"),
        ("钻石及以上", "DIAMOND"),
        ("大师及以上", "MASTER"),
        ("全部段位", "IRON"),
    )

    def __init__(self, ranks: str = rank_filter.DEFAULT_RANKS) -> None:
        super().__init__()
        self.setToolTip("名次统计用哪些段位的对局（和 MetaTFT 网页一样多选，默认铂金及以上）。\n"
                        "影响阵容榜的档位和平均名次、装备评级和适配英雄；阵容详情、出装、站位 MetaTFT 不分段位。")
        menu = StickyMenu(self)
        for label, lowest in self.PRESETS:
            action = menu.addAction(label)
            action.triggered.connect(lambda _checked=False, low=lowest: self._preset(low))
        menu.addSeparator()
        self.actions_by_rank = {}
        for rank_id, name in rank_filter.RANKS:
            action = menu.addAction(name)
            action.setCheckable(True)
            self.actions_by_rank[rank_id] = action
        menu.aboutToHide.connect(self._apply)
        self.rank_menu = menu
        self.setMenu(menu)
        self.ranks = ""
        self.set_ranks(ranks)

    def set_ranks(self, ranks: str) -> None:
        """从外面设（不发信号）。"""
        self.ranks = rank_filter.normalize(ranks)
        picked = set(self.ranks.split(","))
        for rank_id, action in self.actions_by_rank.items():
            action.setChecked(rank_id in picked)
        self.setText(f"段位 {rank_filter.short_label(self.ranks)}")

    def checked(self) -> str:
        return rank_filter.normalize([r for r, a in self.actions_by_rank.items() if a.isChecked()])

    def _preset(self, lowest: str) -> None:
        picked = set(rank_filter.and_above(lowest).split(","))
        for rank_id, action in self.actions_by_rank.items():
            action.setChecked(rank_id in picked)
        self._apply()

    def _apply(self) -> None:
        """菜单关上时（或点了常用项）：勾选有变化就发信号。全部取消勾选等于默认。"""
        new = self.checked()
        changed = new != self.ranks
        self.set_ranks(new)
        if changed:
            self.ranks_changed.emit(new)
