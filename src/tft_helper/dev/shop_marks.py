"""购买框上的标记和小窗的“合奏”页（开发者功能）。哪张牌该标什么在 shop.py 里认，这里只管显示。

- 已经有的棋子：整张牌套一个亮黄的框，画的右下角写“已有”；阵容规划器里的英雄写“买过”、框是虚线：牌上看不出后来卖没卖掉；
- 合奏棋子：右下角写“合奏”；还没有的套青色的框，已经有的用黄框、两个标签都写。

标记都画在牌上空着的地方：框在牌的外面一圈，标签在画的右下角。左上角的阵容规划器标记和星星、右上角的解锁标记、
左下角的羁绊、下面的名字和价钱都不挡。⋯ 菜单里可以关掉。
"""

from __future__ import annotations

import re

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from tft_helper.advisor import unlock_text
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.collab import collab_trait
from tft_helper.dev.shop import CARD_BOTTOM, CARD_TOP, ShopCard, ShopIndex, ShopView, ShopWatcher
from tft_helper.ui.badges import FONT, GameLabels
from tft_helper.ui.icons import IconCache
from tft_helper.ui.live import ScreenWorker
from tft_helper.ui.overlay import Overlay, rich_label, scroll
from tft_helper.ui.theme import STAR, dim, e, p, span
from tft_helper.ui.widgets import FlowLayout, UnitTile

OWNED, COLLAB = "#ffe600", "#19e3ff"        # 亮黄、亮青
INK = "#14120a"                             # 标签上的字
SETTING = "shop_marks"
BONUS_GIFT = "DA_BonusGift"                 # 意外之礼
ORBS = {"DA_Collab19": "法球的颜色看阶段：第 2 阶段银色，第 3 阶段蓝色，第 4 阶段起金色。"}    # MetaTFT 名字说明里的战利品表，按赛季写

# 位置都是画面高 1080 时的像素，从牌的左上角（画的上沿）算
FRAME = (-3.5, -8.0, 194.5, 149.0)          # 框：左、上、右、下。上面要高出星星
FRAME_WIDTH = 4.0
DASHES = (3.0, 1.5)                         # “买过”的虚线：画多长、空多长，单位是线宽
TAG_RIGHT, TAG_BOTTOM, TAG_SIZE, TAG_GAP = 187.0, 109.0, (43.0, 21.0), 3.0

LIST_GROUPS = 3                             # 还剩这么几组可能时，把每一组都列出来


def tags(card: ShopCard) -> list[tuple[str, str]]:
    """右下角的标签，从下往上：文字、颜色。"""
    mine = "买过" if card.planned else "已有"
    return [(text, color) for on, text, color in ((card.owned, mine, OWNED), (card.collab, "合奏", COLLAB)) if on]


class ShopMarks(GameLabels):
    """盖在购买框上的透明窗口，鼠标点得穿。"""

    def __init__(self) -> None:
        super().__init__("购买框标记")
        self.cards: tuple[ShopCard, ...] = ()
        self._frames: list[QRectF] = []
        self._unit = 1.0                    # 画面高 1080 时的一个像素，在窗口里是几个（逻辑）像素

    def show_view(self, view: ShopView | None) -> None:
        cards = view.marked if view is not None else ()
        if not cards:
            self.cards, self._frames = (), []
            self.hide()
            return
        if cards == self.cards and self.isVisible():
            return
        dpr = self.dpr()
        self.cards = cards
        self._unit = cards[0].rect.height / (CARD_BOTTOM - CARD_TOP) / dpr
        x0, y0, x1, y1 = (v * self._unit for v in FRAME)
        corners = [((c.rect.left - view.game.left) / dpr, (c.rect.top - view.game.top) / dpr) for c in cards]
        self._frames = self.place(view.game, [QRectF(x + x0, y + y0, x1 - x0, y1 - y0) for x, y in corners], dpr)

    def paintEvent(self, _event) -> None:
        if not self.cards:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for card, frame in zip(self.cards, self._frames):
            self._paint_card(p, card, frame)
        p.end()

    def _paint_card(self, p: QPainter, card: ShopCard, frame: QRectF) -> None:
        u = self._unit
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor(OWNED if card.owned else COLLAB), FRAME_WIDTH * u)
        if card.owned and card.planned:
            pen.setDashPattern(DASHES)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(pen)
        p.drawRoundedRect(frame, 4 * u, 4 * u)
        font = QFont(FONT)
        font.setPixelSize(max(9, round(15 * u)))
        font.setBold(True)
        p.setFont(font)
        width, height = TAG_SIZE
        right, bottom = frame.left() + (TAG_RIGHT - FRAME[0]) * u, frame.top() + (TAG_BOTTOM - FRAME[1]) * u
        for text, color in tags(card):
            tag = QRectF(right - width * u, bottom - height * u, width * u, height * u)
            p.setPen(QPen(QColor(INK), u))
            p.setBrush(QColor(color))
            p.drawRoundedRect(tag, 3 * u, 3 * u)
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
            bottom -= (height + TAG_GAP) * u


# ---- 小窗的那一页 --------------------------------------------------------------


def guide_html(snap: Snapshot) -> str:
    """合奏怎么用。数字都从 MetaTFT 的说明里来，改版以后跟着变。"""
    trait = collab_trait(snap)
    if trait is None:
        return dim("这个赛季没有合奏。")
    desc = re.sub(r"[（(]/\d+[)）]", "", trait.desc)                  # 说明最后的“(现在几层/7)”，几层只有游戏里才有
    parts = [f"<b>{e(trait.name)}</b>　{'、'.join(f'{n} 人' for n in trait.breakpoints)}各有一档加成"]
    parts += [e(line) for line in desc.splitlines() if line.strip()]
    if trait.id in ORBS:
        parts.append(ORBS[trait.id])
    gift = snap.augments.get(BONUS_GIFT)
    if gift is not None:
        parts.append(f"搭配海克斯 <b>{e(gift.name)}</b>：{e(' '.join(gift.desc.split()))}")
    parts += [f"<b>{e(u.name)}</b> 本来就有合奏，要先解锁：{e(unlock_text(snap, u.id))}" for u in snap.champions() if trait.id in u.traits and u.unlock]
    return "".join(p(part, top=6) for part in parts)


def progress(view: ShopView) -> str:
    """知道几个了、一共几个。还没推出是哪一组时，不知道一共几个。"""
    return f"{len(view.collab) + len(view.deduced)}/{len(view.groups[0]) if len(view.groups) == 1 else '?'}"


def group_text(snap: Snapshot, view: ShopView) -> str:
    """这一局是哪一组、还剩哪几组可能。"""
    def names(units: tuple[str, ...]) -> str:
        return "、".join(snap.name(u) + ("（要解锁）" if snap.units[u].unlockable else "") for u in units if u not in view.collab)

    if not view.collab:
        return "每局抽一组，五六个英雄。在购买框里见到一两个，多半就能推出整组。" if collab_trait(snap) else ""
    if view.deduced:
        return f"推出来的，还没在购买框里见到：{names(view.deduced)}。"
    if len(view.groups) > LIST_GROUPS:
        return f"还剩 {len(view.groups)} 组可能，再见到一两个就知道了。"
    if len(view.groups) > 1:
        return f"还剩 {len(view.groups)} 组可能，另外几个是 {'；或者 '.join(names(g) for g in view.groups)}。"
    return ""


class CollabPage(QWidget):
    """这一局的合奏棋子：在购买框里见到的，和推出来的；下面是合奏怎么用。"""

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.snap: Snapshot | None = None
        self.view = ShopView()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.title = rich_label()
        layout.addWidget(self.title)
        self.found = QWidget()
        self.found_layout = FlowLayout(self.found, spacing=4)
        layout.addWidget(self.found)
        self.note = rich_label()
        layout.addWidget(self.note)
        self.guide = rich_label()
        body = QWidget()
        inside = QVBoxLayout(body)
        inside.setContentsMargins(0, 0, 6, 0)
        inside.addWidget(self.guide)
        inside.addStretch(1)
        layout.addWidget(scroll(body), 1)
        self.tiles: list[UnitTile] = []
        self._refresh()

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        self.guide.setText(guide_html(snap))
        self._fill(())
        self._refresh()

    def set_view(self, view: ShopView) -> None:
        self.view = view
        self._refresh()

    def _refresh(self) -> None:
        view, units = self.view, self.view.collab + self.view.deduced
        self.title.setText(f"<b>这一局的合奏棋子</b>　{span(progress(view), STAR, bold=True) if units else ''}")
        lines = (group_text(self.snap, view) if self.snap is not None else "", view.note)
        self.note.setText("<br>".join(dim(line, 10) for line in lines if line))
        if self.snap is not None and [t.unit_id for t in self.tiles] != list(units):
            self._fill(units)

    def _fill(self, units: tuple[str, ...]) -> None:
        while (item := self.found_layout.takeAt(0)) is not None:
            item.widget().hide()
            item.widget().deleteLater()
        self.tiles = [UnitTile(self.icons, self.snap, unit) for unit in units]
        self.icons.prefetch(list(units))
        for tile in self.tiles:
            self.found_layout.addWidget(tile)
        self.found.setVisible(bool(units))
        self.found.updateGeometry()


# ---- 接到小窗上 ----------------------------------------------------------------


class ShopWorker(ScreenWorker):
    """在后台线程里看购买框，changed 带的是 ShopView。"""

    def __init__(self, make_watcher=ShopWatcher) -> None:
        super().__init__(lambda: make_watcher(lambda: self.index), ShopView, "tft-dev-shop")
        self.index: ShopIndex | None = None

    def set_snapshot(self, snap: Snapshot) -> None:
        self.index = ShopIndex(snap)


class ShopFeature(QObject):
    """⋯ 菜单里的开关（默认开，关了会记住）、后台线程、标记和“合奏”页。数据下载好才开始看画面。"""

    def __init__(self, window: Overlay, worker: ShopWorker | None = None) -> None:
        super().__init__(window)
        self.window = window
        self.wanted = False                      # “实时”页要用认到的合奏：标记关着也看，只是不画
        self.worker = worker or ShopWorker()
        self.marks = ShopMarks()
        self.page = CollabPage(window.icons)
        self.tab = window.add_page("合奏", self.page)
        actions = window.menu.actions()
        self.action = QAction("标出购买框里合奏、已有的棋子（开发者）", window.menu)
        self.action.setCheckable(True)
        self.action.setChecked(bool(window.settings.get(SETTING, True)))
        self.action.toggled.connect(self._toggled)
        window.menu.insertAction(actions[actions.index(window.dev_action) + 1], self.action)
        self.worker.changed.connect(self._show)
        window.store.loaded.connect(self._loaded)
        self._show(self.worker.view)

    def _loaded(self, snap: Snapshot) -> None:
        self.page.set_snapshot(snap)
        self.worker.set_snapshot(snap)
        if self.action.isChecked() or self.wanted:
            self.worker.start()

    def _toggled(self, on: bool) -> None:
        self.window.settings.set(SETTING, on)
        self._switch()
        self._show(self.worker.view)

    def want(self, on: bool) -> None:
        """“实时”页要不要用认到的合奏。"""
        if on != self.wanted:
            self.wanted = on
            self._switch()

    def _switch(self) -> None:
        if not (self.action.isChecked() or self.wanted):
            self.worker.stop()
        elif self.worker.index is not None:
            self.worker.start()

    def _show(self, view: ShopView) -> None:
        on = self.action.isChecked()
        shown = view if on else ShopView(note="在 ⋯ 菜单里关掉了。")
        self.marks.show_view(view if on else None)
        self.page.set_view(shown)
        self.window.tab_buttons[self.tab].setText(f"合奏 {progress(shown)}" if shown.collab else "合奏")

    def close(self) -> None:
        if self.worker.running:
            self.worker.stop(timeout=2.0)
        self.marks.show_view(None)
