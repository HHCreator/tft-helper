"""“选路”页（开发者功能）：按“装备”页点的装备、手里几张关键牌、几家在抢，排出几条路。

- 装备直接用“装备”页的（散件、成装都算），改装备回“装备”页点，或者打开“认装备”自动填；
- 上面选现在到哪一回合；点关键牌的头像加张数，点下面的“几家”改同行。没点过的按平时算；
- 阵容的详情第一次打开这一页时在后台下载（routes_load.py），数据每小时更新时跟着换。
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QShowEvent
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from tft_helper.advisor import unlock_text
from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import DOUBT, START, Advice, Hand, KeyUnit, Planner, Round, Route, round_text
from tft_helper.dev.routes_load import load_planner
from tft_helper.kit.cache import CachingClient
from tft_helper.ui.icons import IconCache
from tft_helper.ui.overlay import ClickableRow, ItemsPage, clear_rows, rich_label, scroll
from tft_helper.ui.theme import DIM, GOOD, STAR, WARN, dim, span, unit_html
from tft_helper.ui.widgets import FlowLayout, ItemStrip, ItemTile, UnitTile

TOP = 4                      # 最多列几条路
KEY_ROUTES = 6               # 没点“全部”时，列前几条路的关键牌
MAX_RIVALS = 7
ROUNDS: tuple[tuple[str, Round], ...] = (
    ("3-2 前", (2, 1)), ("3-2", (3, 2)), ("3-5", (3, 5)), ("4-2", (4, 2)), ("5-1 后", (5, 1)),
)


def step(value: int | None, delta: int, limit: int) -> int | None:
    """点一下以后的数：没写过时左键变 1、右键变 0；已经是 0 再点右键就是不写。"""
    if value is None:
        return 1 if delta > 0 else 0
    if value == 0 and delta < 0:
        return None
    return min(value + delta, limit)


class KeyTile(QWidget):
    """一张关键牌：头像和手里几张（左键 +1，右键 −1），最下面是几家在抢（一样点）。"""

    copies_clicked = Signal(str, int)
    rivals_clicked = Signal(str, int)

    def __init__(self, icons: IconCache, snap: Snapshot, key: KeyUnit) -> None:
        super().__init__()
        self.key = key
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(UnitTile(icons, snap, key.unit), 0, Qt.AlignmentFlag.AlignHCenter)
        self.copies = QLabel()
        self.rivals = QLabel()
        self.copies.setToolTip("手里几张（1 个两星算 3 张）：左键 +1，右键 −1；没点过的按平时算")
        self.rivals.setToolTip("同桌另外几家在用这张牌：左键 +1，右键 −1；没点过的按平时算")
        for label in (self.copies, self.rivals):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFixedHeight(16)
            box.addWidget(label)
        self.rivals.setStyleSheet("background:rgba(255,255,255,18); border-radius:4px")
        self.setFixedWidth(48)

    def set_values(self, copies: int | None, usual_copies: int, rivals: int | None, usual_rivals: float) -> None:
        self.copies.setText(dim(f"约 {usual_copies} 张", 10) if copies is None else span(f"{copies} 张", GOOD, bold=True, size=11))
        self.rivals.setText(dim(f"约 {usual_rivals:.1f} 家", 10) if rivals is None
                            else span(f"{rivals} 家", WARN if rivals else GOOD, bold=True, size=11))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.accept()   # 接住按下，松开时才收得到

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        delta = {Qt.MouseButton.LeftButton: 1, Qt.MouseButton.RightButton: -1}.get(event.button())
        spot = event.position().toPoint()
        if delta is None or not self.rect().contains(spot):
            return
        clicked = self.rivals_clicked if spot.y() >= self.rivals.y() else self.copies_clicked
        clicked.emit(self.key.unit, delta)


class RouteCard(ClickableRow):
    """一条路：预计名次、名字、现在该做什么；用得上的装备；每张关键牌追到的概率。点了打开阵容。"""

    def __init__(self, icons: IconCache, planner: Planner, route: Route, advice: Advice) -> None:
        picked = route is advice.pick
        super().__init__(route.comp.id, card_title_html(route, picked=picked, locked=advice.lock is not None))
        self.setProperty("target", "true" if picked else "false")
        row = QHBoxLayout()
        row.setSpacing(3)
        for item, _ in route.items:
            row.addWidget(ItemTile(icons, planner.snap, item, size=20))
        self.why = rich_label(card_why_html(route))
        self.why.setContentsMargins(3, 0, 0, 0)
        row.addWidget(self.why, 1, Qt.AlignmentFlag.AlignVCenter)
        self.box.addLayout(row)
        self.keys = rich_label(card_keys_html(planner, route))
        self.box.addWidget(self.keys)
        for label in (self.why, self.keys):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def card_title_html(route: Route, *, picked: bool, locked: bool) -> str:
    """picked：是首选；locked：首选已经该锁了，别的路就只是备选。首选到了定阵的回合却不划算时，写先别锁。"""
    when = "" if route.ready else f"，{round_text(route.lock_at)} 定"
    if picked:
        what = span(("现在锁" if locked else "先别锁" if route.ready else "首选") + when, STAR, bold=True)
    else:
        what = dim(("备选" if locked or route.ready else "先留着") + when)
    return f"{span(f'{route.place:.2f}', STAR if picked else DIM, bold=True, size=13)}　<b>{route.comp.name}</b>　{what}"


def _change(name: str, value: float) -> str:
    """手牌、同行让预计名次变了多少；几乎没变时不写。"""
    if abs(value) < 0.05:
        return ""
    return "，" + span(f"{name}{'让它好' if value < 0 else '让它差'} {abs(value):.2f}", GOOD if value < 0 else WARN)


def card_why_html(route: Route) -> str:
    return dim(f"平时 {route.comp.avg:.2f}") + _change("手牌", route.cards) + _change("同行", route.crowd)


def card_keys_html(planner: Planner, route: Route) -> str:
    parts = [f"{unit_html(planner.snap, k.key.unit)} {k.chance:.0%}" for k in route.keys]
    text = dim("追到的概率：") + "　".join(parts)
    start = planner.start_copies(route.comp)
    if start is not None and start[0].cost < 4:
        key, counts = start
        words = [f"{who} {'追不到' if n is None else f'{n} 张'}" for who, n in zip(("没人抢", "一家在抢", "两家在抢"), counts)]
        text += "<br>" + dim(f"{planner.snap.short_name(key.unit)}起步：" + "，".join(words))
    for unit in planner.locked(route.comp):
        text += "<br>" + dim(f"{planner.snap.short_name(unit)} 要先解锁{'，得攒几回合' if planner.slow(unit) else ''}：{unlock_text(planner.snap, unit)}")
    return text


class RoutesPage(QWidget):
    open_comp = Signal(str)
    edit_items = Signal()
    _progress = Signal(object, int, int)
    _loaded = Signal(object, object, str)    # Snapshot, Planner, 要提醒的话
    _failed = Signal(object, str)

    def __init__(
        self, items: ItemsPage, icons: IconCache, *, client_factory: Callable[[], MetaTftClient] = CachingClient,
        load: Callable[..., tuple[Planner, str]] = load_planner,
    ) -> None:
        super().__init__()
        self.items = items
        self.icons = icons
        self._factory = client_factory
        self._load = load
        self.snap: Snapshot | None = None
        self.planner: Planner | None = None
        self.advice: Advice | None = None
        self.note = ""
        self.copies: dict[str, int] = {}
        self.rivals: dict[str, int] = {}
        self._keys: dict[str, KeyUnit] = {}      # 列过的关键牌：点过张数的，换了装备也留着
        self._loading: Snapshot | None = None
        self.tiles: list[KeyTile] = []
        self.cards: list[RouteCard] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("手里的装备")
        title.setStyleSheet("font-weight:bold")
        self.strip = ItemStrip(spacing=2)
        self.edit = QPushButton("改装备")
        self.clear = QPushButton("清空手牌")
        head.addWidget(title)
        head.addWidget(self.strip, 1)
        for button in (self.edit, self.clear):
            button.setObjectName("small")
            head.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        rounds = QHBoxLayout()
        rounds.setSpacing(4)
        rounds.addWidget(QLabel("现在到"))
        self.rounds = QButtonGroup(self)
        for i, (name, _) in enumerate(ROUNDS):
            button = QPushButton(name)
            button.setObjectName("level")
            button.setCheckable(True)
            button.setChecked(i == 0)
            self.rounds.addButton(button, i)
            rounds.addWidget(button)
        rounds.addStretch(1)
        self.everything = QPushButton("全部关键牌")
        self.everything.setObjectName("small")
        self.everything.setCheckable(True)
        self.everything.setToolTip(f"平时只列前 {KEY_ROUTES} 条路的关键牌，按下后列出接得上手里装备的所有路的")
        rounds.addWidget(self.everything)
        layout.addLayout(rounds)
        self.status = rich_label()
        layout.addWidget(self.status)
        self.retry = QPushButton("重试")
        self.retry.setObjectName("small")
        self.retry.hide()
        layout.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        body = QWidget()
        inner = QVBoxLayout(body)
        inner.setContentsMargins(0, 0, 6, 0)
        inner.setSpacing(6)
        self.tile_box = QWidget()
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.tile_box.setSizePolicy(policy)
        self.flow = FlowLayout(self.tile_box, spacing=2, line_spacing=6)
        inner.addWidget(self.tile_box)
        self.result = rich_label()
        inner.addWidget(self.result)
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.list.addStretch(1)
        inner.addLayout(self.list, 1)
        layout.addWidget(scroll(body), 1)

        self.edit.clicked.connect(lambda _c=False: self.edit_items.emit())
        self.clear.clicked.connect(self.clear_hand)
        self.rounds.idClicked.connect(lambda _i: self.refresh())
        self.everything.toggled.connect(lambda _on: self.refresh())
        self.retry.clicked.connect(self.load)
        self.items.changed.connect(self.refresh)
        self._progress.connect(self._on_progress)
        self._loaded.connect(self._on_loaded)
        self._failed.connect(self._on_failed)

    # ---- 数据 ----
    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        if self.isVisible():
            self.load()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.load()

    def load(self) -> None:
        """后台下载这份数据的阵容详情；已经有了、正在下载时什么都不做。"""
        snap = self.snap
        if snap is None:
            self.status.setText(dim("阵容数据还没下载好，下好后自动排。"))
            return
        if self._loading is not None or (self.planner is not None and self.planner.snap is snap):
            return
        self._loading = snap
        self.retry.hide()
        if self.planner is None:
            self.status.setText(dim("正在下载每个阵容的详情（第一次约 10 秒）…"))
        threading.Thread(target=self._run, args=(snap,), name="tft-dev-routes", daemon=True).start()

    def _run(self, snap: Snapshot) -> None:
        try:
            with self._factory() as client:
                planner, note = self._load(client, snap, progress=lambda i, n: self._progress.emit(snap, i, n))
        except MetaTftError as exc:
            self._failed.emit(snap, str(exc))
        except Exception as exc:  # noqa: BLE001 — 接口改版等意外也要在页面上说出来
            self._failed.emit(snap, f"{type(exc).__name__}: {exc}")
        else:
            self._loaded.emit(snap, planner, note)

    def _on_progress(self, snap: Snapshot, done: int, total: int) -> None:
        if snap is self._loading and self.planner is None:
            self.status.setText(dim(f"正在下载每个阵容的详情 {done}/{total}…"))

    def _on_loaded(self, snap: Snapshot, planner: Planner, note: str) -> None:
        self._loading = None
        self.planner, self.note = planner, note
        if snap is not self.snap:   # 下载途中换了数据（换段位、每小时更新）
            self.load()
        self.refresh()

    def _on_failed(self, _snap: Snapshot, error: str) -> None:
        self._loading = None
        self.status.setText(span(f"阵容详情没下载下来：{error}", WARN))
        self.status.show()
        self.retry.show()

    # ---- 手里的局面 ----
    @property
    def now(self) -> Round:
        return ROUNDS[self.rounds.checkedId()][1]

    def hand(self) -> Hand:
        return Hand(self.items.built(), self.items.have(), dict(self.copies) or None, dict(self.rivals), self.now)

    def clear_hand(self) -> None:
        self.copies.clear()
        self.rivals.clear()
        self.refresh()

    def _step_copies(self, unit: str, delta: int) -> None:
        self._put(self.copies, unit, step(self.copies.get(unit), delta, self._keys[unit].need))

    def _step_rivals(self, unit: str, delta: int) -> None:
        self._put(self.rivals, unit, step(self.rivals.get(unit), delta, MAX_RIVALS))

    def _put(self, table: dict[str, int], unit: str, value: int | None) -> None:
        if value is None:
            table.pop(unit, None)
        else:
            table[unit] = value
        self.refresh()

    # ---- 显示 ----
    def refresh(self) -> None:
        snap, planner = self.snap, self.planner
        if snap is None or planner is None:
            return
        self.strip.set_tiles([
            ItemTile(self.icons, snap, item, size=20, caption=f"×{n}" if n > 1 else "")
            for item, n in (self.items.built() | self.items.have()).items()
        ])
        hand = self.hand()
        advice = self.advice = planner.advise(hand, TOP)
        # 列哪些关键牌不看点过的张数，点的时候格子才不会换位置
        neutral = planner.advise(replace(hand, copies=None, rivals={}), 0 if self.everything.isChecked() else KEY_ROUTES)
        for shown in (neutral, advice):
            self._keys.update({k.unit: k for k in shown.units})
        listed = {k.unit for k in neutral.units} | set(self.copies) | set(self.rivals)
        self._show_tiles(sorted((self._keys[u] for u in listed), key=lambda k: (k.cost, k.unit)))
        notes = [self.note] if self.note else []
        if advice.doubted:
            notes.append(f"没列 {'、'.join(c.name for c in advice.doubted)}：tactics.tools 的平均名次比 MetaTFT 差 {DOUBT} 以上，两家对不上")
        self.status.setText("<br>".join(dim(n) for n in notes))
        self.status.setVisible(bool(notes))
        self.result.setText(f"<b>{planner.headline(advice, hand)}</b>")
        clear_rows(self.list)
        self.cards = []
        for route in advice.routes:
            card = RouteCard(self.icons, planner, route, advice)
            card.clicked.connect(self.open_comp)
            self.list.insertWidget(self.list.count() - 1, card)
            self.cards.append(card)

    def _show_tiles(self, units: list[KeyUnit]) -> None:
        """关键牌没变时只改数字，不重建格子。"""
        planner = self.planner
        if [t.key.unit for t in self.tiles] != [k.unit for k in units]:
            for tile in self.tiles:
                self.flow.removeWidget(tile)
                tile.hide()
                tile.setParent(None)
                tile.deleteLater()
            self.tiles = [KeyTile(self.icons, planner.snap, key) for key in units]
            for tile in self.tiles:
                tile.copies_clicked.connect(self._step_copies)
                tile.rivals_clicked.connect(self._step_rivals)
                self.flow.addWidget(tile)
            self.flow.invalidate()
            self.tile_box.updateGeometry()
            self.tile_box.setVisible(bool(units))
        for tile in self.tiles:
            unit, cost = tile.key.unit, tile.key.cost
            usual = 0 if self.copies and cost < 4 else START[cost]
            tile.set_values(self.copies.get(unit), usual, self.rivals.get(unit), planner.users(unit))

    def text(self) -> str:
        """这一页现在显示的文字（测试用）。"""
        labels = [self.status, self.result] + [x for c in self.cards for x in (c.label, c.why, c.keys)]
        return "\n".join(label.text() for label in labels if not label.isHidden())
