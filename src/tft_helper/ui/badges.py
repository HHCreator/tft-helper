"""盖在游戏画面上的透明小标签：海克斯三选一时，在每张卡的标题上方显示 MetaTFT 的强度档。

只显示强度档（S / A / B / C / D，不在强度榜上的写“未上榜”），不显示胜率和平均名次（Riot 的规定，
见 vision/watcher.py）。推算出有卡、但没认出来的位置，显示一个灰色的“没认出”，免得以为只有这几张。

鼠标点击会穿透这个窗口落到游戏上：它不接收任何输入，也不改动游戏画面。窗口只有几个标签那么大
（不是整个游戏画面），而且只在识别结果变化时重画。截图时也截不到它（见 vision/screen.py）。
"""

from __future__ import annotations

import math
from typing import Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from tft_helper.ui.theme import TIER_COLORS
from tft_helper.vision.screen import Rect
from tft_helper.vision.watcher import AugmentView

FONT = "Microsoft YaHei UI"
LABEL_W = 112
LABEL_H = 30
GAP = 6
MARGIN = 3
TEXT = "#e8ebf2"
GREY = "#9aa3b5"


def label_rects(view: AugmentView, dpr: float) -> tuple[list[QRectF], list[QRectF]]:
    """每张卡的标签、每个没认出的位置的标签：相对游戏画面左上角的逻辑坐标，在标题上方居中。"""
    g = view.game
    if g is None:
        return [], []

    def above(rect) -> QRectF:
        cx = (rect.left - g.left + rect.width / 2) / dpr
        top = (rect.top - g.top) / dpr
        return QRectF(cx - LABEL_W / 2, top - LABEL_H - GAP, LABEL_W, LABEL_H)

    return [above(c.title) for c in view.cards], [above(m) for m in view.missing]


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
        for card, rect in zip(self.view.cards, self._labels):
            self._paint_label(p, rect, card.augment.tier)
        for rect in self._gaps:
            paint_missing(p, rect)
        p.end()

    def _paint_label(self, p: QPainter, rect: QRectF, tier: str) -> None:
        color = QColor(TIER_COLORS.get(tier, GREY))
        paint_box(p, rect, color if tier else None)
        square = QRectF(rect.left() + 5, rect.top() + 4, rect.height() - 8, rect.height() - 8)
        path = QPainterPath()
        path.addRoundedRect(square, 4, 4)
        p.fillPath(path, color if tier else QColor(GREY))
        p.setPen(QColor("#11151f"))
        p.setFont(QFont(FONT, 11, QFont.Weight.Bold))
        p.drawText(square, Qt.AlignmentFlag.AlignCenter, tier or "?")
        text = rect.adjusted(square.width() + 10, 0, -4, 0)
        p.setPen(QColor(TEXT if tier else GREY))
        p.setFont(QFont(FONT, 9))
        p.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "强度档" if tier else "未上榜")
