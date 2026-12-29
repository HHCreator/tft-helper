"""盖在游戏画面上的透明小标签：

- 海克斯三选一时，在每张卡的标题上方显示 MetaTFT 的强度档和分类（AugmentBadges，分类见 data/augtags.py）；
- 选装备时，在每张卡片上名字下面的空处显示装备的评级和适配英雄（ItemBadges）。

只显示档位（S / A / B / C / D，不在强度榜上的海克斯写“未上榜”）和这张卡本身给什么，对谁都一样；不显示胜率和
平均名次（Riot 的规定，见 vision/watcher.py）。推算出有卡、但没认出来的位置，显示一个灰色的“没认出”，免得以为只有这几张。

鼠标点击会穿透这些窗口落到游戏上：它们不接收任何输入，也不改动游戏画面。窗口只有几个标签那么大
（不是整个游戏画面），而且只在要显示的东西变化时重画。截图会截到它们（见 vision/screen.py），所以都画在名字旁边空着的地方，不挡要认的字。
"""

from __future__ import annotations

import math
from typing import Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from tft_helper import advisor
from tft_helper.data.models import Augment
from tft_helper.ui.icons import IconCache
from tft_helper.ui.store import DataStore
from tft_helper.ui.theme import KIND_COLORS, TIER_COLORS
from tft_helper.ui.widgets import draw_framed_portrait, draw_tier
from tft_helper.vision.screen import Rect
from tft_helper.vision.watcher import AugmentView

FONT = "Microsoft YaHei UI"
LABEL_W = 112          # 至少这么宽（没有分类的、没认出的也是）
LABEL_H = 30
MAX_ROOM = 0.35        # 最多占游戏画面高度的这个比例：相邻两张卡的中心相距约 0.376
MAX_DETAILS = 3        # 细标注最多写几个
SEPARATOR = " · "
CHIP_PAD = 5
GAP = 6
MARGIN = 3
TEXT = "#e8ebf2"
GREY = "#9aa3b5"


def small_font(bold: bool = False) -> QFont:
    return QFont(FONT, 9, QFont.Weight.Bold if bold else QFont.Weight.Normal)


def text_width(text: str, bold: bool = False) -> float:
    return QFontMetricsF(small_font(bold)).horizontalAdvance(text)


def label_text(aug: Augment, room: float) -> tuple[str, float]:
    """标签上主类后面的那行字，和整个标签多宽。房间不够时少写几个细标注。"""
    fixed = LABEL_H - 8 + 10 + 8 + sum(text_width(k, True) + 2 * CHIP_PAD + 4 for k in aug.kinds)
    if not aug.kinds:
        return ("强度档" if aug.tier else "未上榜"), LABEL_W
    details = [] if aug.tier else ["未上榜"]
    details += aug.details[:MAX_DETAILS]
    while details and fixed + 2 + text_width(SEPARATOR.join(details)) > room:
        details.pop()
    text = SEPARATOR.join(details)
    return text, max(LABEL_W, fixed + (2 + text_width(text) if text else 0))


def label_room(view: AugmentView, dpr: float) -> float:
    return MAX_ROOM * view.game.height / dpr


def label_rects(view: AugmentView, dpr: float) -> tuple[list[QRectF], list[QRectF]]:
    """每张卡的标签、每个没认出的位置的标签：相对游戏画面左上角的逻辑坐标，在标题上方居中。"""
    g = view.game
    if g is None:
        return [], []

    def above(rect, width: float = LABEL_W) -> QRectF:
        cx = (rect.left - g.left + rect.width / 2) / dpr
        top = (rect.top - g.top) / dpr
        return QRectF(cx - width / 2, top - LABEL_H - GAP, width, LABEL_H)

    room = label_room(view, dpr)
    return [above(c.title, label_text(c.augment, room)[1]) for c in view.cards], [above(m) for m in view.missing]


class GameLabels(QWidget):
    """标签窗口的公共部分：不接鼠标、不抢焦点、总在最前，大小刚好包住几个标签。"""

    def __init__(self, title: str) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(title)

    @staticmethod
    def dpr() -> float:
        screen = QGuiApplication.primaryScreen()
        return screen.devicePixelRatio() if screen else 1.0

    def place(self, game: Rect, rects: Sequence[QRectF], dpr: float) -> list[QRectF]:
        """把窗口摆到刚好包住 rects 的地方并显示出来。rects 是相对游戏画面左上角的逻辑坐标，返回它们在窗口里的位置。"""
        bounds = rects[0]
        for rect in rects[1:]:
            bounds = bounds.united(rect)
        bounds = bounds.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)
        left = math.floor(game.left / dpr + bounds.left())
        top = math.floor(game.top / dpr + bounds.top())
        right = math.ceil(game.left / dpr + bounds.right())
        bottom = math.ceil(game.top / dpr + bounds.bottom())
        dx, dy = left - game.left / dpr, top - game.top / dpr
        self.setGeometry(left, top, right - left, bottom - top)
        if not self.isVisible():
            self.show()
        self.update()
        return [r.translated(-dx, -dy) for r in rects]


def paint_box(p: QPainter, rect: QRectF, border: QColor | None = None) -> None:
    """标签的深色底；border 是边框颜色，没有时是淡淡的白边。"""
    path = QPainterPath()
    path.addRoundedRect(rect, 6, 6)
    p.fillPath(path, QColor(16, 20, 30, 225))
    p.setPen(QPen(border or QColor(255, 255, 255, 60), 1.5 if border else 1))
    p.drawPath(path)


def paint_missing(p: QPainter, rect: QRectF) -> None:
    paint_box(p, rect)
    p.setPen(QColor(GREY))
    p.setFont(QFont(FONT, 9))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "没认出")


class AugmentBadges(GameLabels):
    def __init__(self) -> None:
        super().__init__("海克斯强度档")
        self.view = AugmentView()
        self._labels: list[QRectF] = []
        self._gaps: list[QRectF] = []

    def show_view(self, view: AugmentView | None) -> None:
        if view is None or not view.visible:
            self.view = AugmentView()
            self._labels, self._gaps = [], []
            self.hide()
            return
        if (view.game, view.cards, view.missing) == (self.view.game, self.view.cards, self.view.missing) and self.isVisible():
            return
        dpr = self.dpr()
        labels, gaps = label_rects(view, dpr)
        self.view = view
        placed = self.place(view.game, labels + gaps, dpr)
        self._labels, self._gaps = placed[:len(labels)], placed[len(labels):]

    def paintEvent(self, _event) -> None:
        if not self.view.visible:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        room = label_room(self.view, self.dpr())
        for card, rect in zip(self.view.cards, self._labels):
            self._paint_label(p, rect, card.augment, room)
        for rect in self._gaps:
            paint_missing(p, rect)
        p.end()

    def _paint_label(self, p: QPainter, rect: QRectF, aug: Augment, room: float) -> None:
        """左边的方块是强度档，然后是主类（有底色），后面是细标注。"""
        tier = aug.tier
        color = QColor(TIER_COLORS.get(tier, GREY))
        paint_box(p, rect, color if tier else None)
        square = QRectF(rect.left() + 5, rect.top() + 4, rect.height() - 8, rect.height() - 8)
        path = QPainterPath()
        path.addRoundedRect(square, 4, 4)
        p.fillPath(path, color if tier else QColor(GREY))
        p.setPen(QColor("#11151f"))
        p.setFont(QFont(FONT, 11, QFont.Weight.Bold))
        p.drawText(square, Qt.AlignmentFlag.AlignCenter, tier or "?")
        x = square.right() + 5
        for kind in aug.kinds:
            chip = QRectF(x, square.top() + 2, text_width(kind, True) + 2 * CHIP_PAD, square.height() - 4)
            path = QPainterPath()
            path.addRoundedRect(chip, 3, 3)
            p.fillPath(path, QColor(KIND_COLORS.get(kind, GREY)))
            p.setPen(QColor("#11151f"))
            p.setFont(small_font(True))
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, kind)
            x = chip.right() + 4
        p.setPen(QColor(TEXT if tier else GREY))
        p.setFont(small_font())
        p.drawText(QRectF(x + (2 if aug.kinds else 0), rect.top(), rect.right() - x, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label_text(aug, room)[0])


class ItemBadges(GameLabels):
    """选装备时的标签：左边的方块是装备的评级，右边是最适合带它的几个英雄，头像角上的字母是它带这件装备的档位。

    适配英雄认出来以后才下载（ui/store.py），没下载到之前先留着位置；下载不到时改画最常带它的英雄，没有字母。"""

    HOLDERS = 4

    def __init__(self, store: DataStore, icons: IconCache) -> None:
        super().__init__("装备评级")
        self.store = store
        self.icons = icons
        self.view = AugmentView()
        self._labels: list[QRectF] = []
        self._gaps: list[QRectF] = []
        icons.changed.connect(self.update)
        store.fits_loaded.connect(lambda _item: self.update())

    def show_view(self, view: AugmentView | None) -> None:
        if view is None or view.game is None or not view.pick or self.store.snapshot is None:
            self.view = AugmentView()
            self._labels, self._gaps = [], []
            self.hide()
            return
        if (view.game, view.pick) == (self.view.game, self.view.pick) and self.isVisible():
            return
        self.store.request_fits([s.item.id for s in view.pick.items])
        dpr = self.dpr()
        rooms = [s.room for s in view.pick.items] + list(view.pick.missing)
        self.view = view
        placed = self.place(view.game, [QRectF((r.left - view.game.left) / dpr, (r.top - view.game.top) / dpr,
                                               r.width / dpr, r.height / dpr) for r in rooms], dpr)
        self._labels, self._gaps = placed[:len(view.pick.items)], placed[len(view.pick.items):]

    def paintEvent(self, _event) -> None:
        if not self.view.pick or self.store.snapshot is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for seen, room in zip(self.view.pick.items, self._labels):
            self._paint_label(p, room, seen.item.id)
        for room in self._gaps:
            w, h = min(room.width(), room.height() * 1.6), room.height() * 0.6
            paint_missing(p, QRectF(room.center().x() - w / 2, room.center().y() - h / 2, w, h))
        p.end()

    def _paint_label(self, p: QPainter, room: QRectF, item_id: str) -> None:
        """标签跟着 room（卡片上空着的那块）放大缩小，在里面居中。"""
        store, snap = self.store, self.store.snapshot
        rating = snap.item_ratings.get(item_id)
        waiting = store.fits_pending(item_id)
        holders = [("", "")] * self.HOLDERS if waiting else advisor.item_holders(snap, item_id, store.fits(item_id), self.HOLDERS)
        pad, gap = room.height() * 0.07, room.height() * 0.06
        most = 1 + self.HOLDERS
        side = min(room.height() - 2 * pad, (room.width() - 2 * pad - gap * most) / most)
        width = side * (1 + len(holders)) + gap * (len(holders) + 1 if holders else 0) + 2 * pad
        box = QRectF(room.center().x() - width / 2, room.center().y() - side / 2 - pad, width, side + 2 * pad)
        tier = rating.tier if rating else ""
        paint_box(p, box, QColor(TIER_COLORS.get(tier, GREY)) if tier else None)
        x, y = box.left() + pad, box.top() + pad
        draw_tier(p, QRectF(x, y, side, side), tier)
        x += side + 2 * gap
        for unit, fit in holders:
            rect = QRectF(x, y, side, side)
            if unit:
                draw_framed_portrait(p, rect, self.icons, snap, unit, tier=fit, border=max(1.5, side / 18))
            else:   # 适配英雄还在下载
                path = QPainterPath()
                path.addRoundedRect(rect, 4, 4)
                p.fillPath(path, QColor(255, 255, 255, 26))
            x += side + gap
