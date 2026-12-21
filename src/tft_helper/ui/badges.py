"""盖在游戏画面上的透明小标签：海克斯三选一时，在每张卡的标题上方显示 MetaTFT 的强度档。

只显示强度档（S / A / B / C / D，不在强度榜上的写“未上榜”），不显示胜率和平均名次（Riot 的规定，
见 vision/watcher.py）。推算出有卡、但没认出来的位置，显示一个灰色的“没认出”，免得以为只有这几张。

鼠标点击会穿透这个窗口落到游戏上：它不接收任何输入，也不改动游戏画面。窗口只有几个标签那么大
（不是整个游戏画面），而且只在识别结果变化时重画。截图时也截不到它（见 vision/screen.py）。
"""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from tft_helper.ui.theme import TIER_COLORS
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


class AugmentBadges(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("海克斯强度档")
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
        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        labels, gaps = label_rects(view, dpr)
        bounds = labels[0]
        for rect in labels[1:] + gaps:
            bounds = bounds.united(rect)
        bounds = bounds.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)
        g = view.game
        left = math.floor(g.left / dpr + bounds.left())
        top = math.floor(g.top / dpr + bounds.top())
        right = math.ceil(g.left / dpr + bounds.right())
        bottom = math.ceil(g.top / dpr + bounds.bottom())
        dx, dy = left - g.left / dpr, top - g.top / dpr
        self._labels = [r.translated(-dx, -dy) for r in labels]
        self._gaps = [r.translated(-dx, -dy) for r in gaps]
        self.view = view
        self.setGeometry(left, top, right - left, bottom - top)
        if not self.isVisible():
            self.show()
        self.update()

    def paintEvent(self, _event) -> None:
        if not self.view.visible:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for card, rect in zip(self.view.cards, self._labels):
            self._paint_label(p, rect, card.augment.tier)
        for rect in self._gaps:
            self._paint_box(p, rect)
            p.setPen(QColor(GREY))
            p.setFont(QFont(FONT, 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "没认出")
        p.end()

    def _paint_box(self, p: QPainter, rect: QRectF, border: QColor | None = None) -> None:
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        p.fillPath(path, QColor(16, 20, 30, 225))
        p.setPen(QPen(border or QColor(255, 255, 255, 60), 1.5 if border else 1))
        p.drawPath(path)

    def _paint_label(self, p: QPainter, rect: QRectF, tier: str) -> None:
        color = QColor(TIER_COLORS.get(tier, GREY))
        self._paint_box(p, rect, color if tier else None)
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
