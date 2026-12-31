"""“选路”页（开发者功能）：手里有谁、装备、选了的海克斯最指着哪三条路（算法见 follow.py）。

- 装备直接用“装备”页的（散件、成装都算），改装备回“装备”页点，或者打开“认装备”自动填；
- 选现在到哪一回合，再点手里的英雄加张数（场上、备战席都算）。平时只列这时候最常见的几个，按“全部英雄”全列出来；
- 海克斯：局内刚认出来的三张会列成按钮，点选了的那张；也可以搜名字；
- 每条路写着手里的什么指着它、这个等级先上谁过渡、关键牌追到的概率；几家在抢这些关键牌，在最下面那一排改；
- 阵容的详情第一次打开这一页时在后台下载（routes_load.py），数据每小时更新时跟着换。谁和谁合得来的数据（“实时”页用）接着在后台取。
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Mapping, Sequence

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPaintEvent, QShowEvent
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from tft_helper import advisor
from tft_helper.advisor import unlock_text
from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev import follow
from tft_helper.dev.picks import LAST, wanted
from tft_helper.dev.routes import DOUBT, Advice, Hand, Planner, Round, Route, round_text
from tft_helper.dev.routes_load import load_planner, renew_pairs
from tft_helper.kit.cache import CachingClient
from tft_helper.ui.icons import IconCache
from tft_helper.ui.overlay import ClickableRow, ItemsPage, clear_rows, rich_label, scroll
from tft_helper.ui.theme import GOOD, STAR, WARN, dim, span, unit_html
from tft_helper.ui.widgets import FlowLayout, ItemStrip, ItemTile, PortraitRow, UnitTile, draw_badge

logger = logging.getLogger(__name__)

COMMON = 24                  # 没点“全部英雄”时，列这个等级场上最常见的几个
MOST_COPIES, MAX_RIVALS = 9, 7
MATCHES = 6                  # 搜海克斯时最多列几个
STRONG, USELESS = 0.4, 0.6   # 手里的神器让一条路好这么多名以上、合好的装备有这么多用不上，才写在卡片上
ROUNDS: tuple[tuple[str, Round], ...] = (
    ("3-2 前", (2, 1)), ("3-2", (3, 2)), ("3-5", (3, 5)), ("4-2", (4, 2)), ("5-1 后", (5, 1)),
)
CLICKS = {Qt.MouseButton.LeftButton: 1, Qt.MouseButton.RightButton: -1}


def step(value: int | None, delta: int, limit: int) -> int | None:
    """点一下以后的数：没写过时左键变 1、右键变 0；已经是 0 再点右键就是不写。"""
    if value is None:
        return 1 if delta > 0 else 0
    if value == 0 and delta < 0:
        return None
    return min(value + delta, limit)


def flow_box(spacing: int = 2, line_spacing: int = 4) -> tuple[QWidget, FlowLayout]:
    """一块放不下自动换行的地方。"""
    box = QWidget()
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    box.setSizePolicy(policy)
    return box, FlowLayout(box, spacing=spacing, line_spacing=line_spacing)


def fill(box: QWidget, flow: FlowLayout, old: Sequence[QWidget], new: Sequence[QWidget]) -> None:
    """把 flow 里的 old 换成 new；一个都没有时整块不占地方。"""
    for widget in old:
        flow.removeWidget(widget)
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()
    for widget in new:
        flow.addWidget(widget)
    flow.invalidate()
    box.updateGeometry()
    box.setVisible(bool(new))


class HandTile(UnitTile):
    """一个英雄，头像右下角是手里几张（左键 +1，右键 −1）。"""

    stepped = Signal(str, int)
    BADGE = 15

    def __init__(self, icons: IconCache, snap: Snapshot, unit: str) -> None:
        super().__init__(icons, snap, unit)
        self.copies = 0
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_copies(self, copies: int) -> None:
        self.copies = copies
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.copies:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            right = (self.width() + self.ICON) / 2 + 2
            draw_badge(p, QRectF(right - self.BADGE, self.STAR_PAD + self.ICON - self.BADGE, self.BADGE, self.BADGE), str(self.copies), GOOD)
            p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.accept()   # 接住按下，松开时才收得到

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in CLICKS and self.rect().contains(event.position().toPoint()):
            self.stepped.emit(self.unit_id, CLICKS[event.button()])


class RivalButton(QPushButton):
    """一张关键牌有几家在抢（左键 +1，右键 −1）；没点过的按平时算。"""

    stepped = Signal(str, int)

    def __init__(self, name: str, unit: str, rivals: int | None, usual: float) -> None:
        super().__init__(f"{name} 约 {usual:.1f} 家" if rivals is None else f"{name} {rivals} 家")
        self.unit = unit
        self.setObjectName("small")
        self.setCheckable(True)
        self.setChecked(rivals is not None)
        self.setToolTip("同桌另外几家在用这张牌：左键 +1，右键 −1；没点过的按平时算")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in CLICKS and self.rect().contains(event.position().toPoint()):
            self.stepped.emit(self.unit, CLICKS[event.button()])


class AugmentPicker(QWidget):
    """选了哪几个海克斯：点局内刚认出来的三张里选了的那张，或者搜名字；再点一下就是没选。"""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.snap: Snapshot | None = None
        self.picked: list[str] = []         # 按选的先后，第一个当 2-1 选的
        self.seen: tuple[str, ...] = ()     # 局内刚认出来的三张
        self.buttons: list[QPushButton] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(QLabel("选了的海克斯"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜名字；按选的先后点，第一个是 2-1 的")
        self.search.setClearButtonEnabled(True)
        head.addWidget(self.search, 1)
        layout.addLayout(head)
        self.box, self.flow = flow_box(4)
        layout.addWidget(self.box)
        self.box.hide()
        self.search.textChanged.connect(lambda _t: self.show_buttons())

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        self.picked = [a for a in self.picked if a in snap.augments]
        self.show_buttons()

    def set_seen(self, augments: Sequence[str]) -> None:
        """局内认出了三选一。认完（卡片收起来）以后留着，等点了选的那张，或者下一次三选一。"""
        if augments and tuple(augments) != self.seen:
            self.seen = tuple(augments)
            self.show_buttons()

    def clear(self) -> None:
        self.picked, self.seen = [], ()
        self.search.clear()
        self.show_buttons()

    def offered(self) -> list[str]:
        """能点的：搜到的；没在搜时是局内刚认出来的。"""
        text = advisor._norm(self.search.text())
        if self.snap is None:
            return []
        if not text:
            return [a for a in self.seen if a in self.snap.augments and a not in self.picked]
        hits = [a for a in self.snap.augments.values() if text in advisor._norm(a.name) and a.id not in self.picked]
        return [a.id for a in sorted(hits, key=lambda a: (len(a.name), a.name))[:MATCHES]]

    def toggle(self, augment: str) -> None:
        if augment in self.picked:
            self.picked.remove(augment)
        else:
            self.picked.append(augment)
            self.seen = ()
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self.show_buttons()
        self.changed.emit()

    def show_buttons(self) -> None:
        old, self.buttons = self.buttons, []
        for augment in (*self.picked, *self.offered()):
            chosen = augment in self.picked
            button = QPushButton(f"{self.snap.name(augment)} ×" if chosen else f"+ {self.snap.name(augment)}")
            button.setObjectName("small")
            button.setCheckable(True)
            button.setChecked(chosen)
            button.setToolTip(self.snap.augments[augment].desc)
            button.clicked.connect(lambda _c=False, a=augment: self.toggle(a))
            self.buttons.append(button)
        fill(self.box, self.flow, old, self.buttons)


class RouteCard(ClickableRow):
    """一条路：名字、现在该做什么；手里的什么指着它；这个等级先上谁过渡；关键牌追到的概率。点了打开阵容。"""

    def __init__(self, icons: IconCache, planner: Planner, hand: Hand, route: Route, *, picked: bool, unlocked: frozenset[str] = frozenset()) -> None:
        super().__init__(route.comp.id, card_title_html(route, picked=picked))
        self.setProperty("target", "true" if picked else "false")
        mine = follow.held(hand)
        row = QHBoxLayout()
        row.setSpacing(3)
        for item, _ in route.items:
            row.addWidget(ItemTile(icons, planner.snap, item, size=20))
        self.why = rich_label(card_why_html(planner, hand, route))
        self.why.setContentsMargins(3 if route.items else 0, 0, 0, 0)
        row.addWidget(self.why, 1, Qt.AlignmentFlag.AlignVCenter)
        self.box.addLayout(row)
        team = QHBoxLayout()
        team.setSpacing(6)
        self.fillers = follow.fillers(planner, hand, route.comp)
        self.team = rich_label(dim(f"{len(self.fillers)} 级常上"))
        self.team.setToolTip("走这条路的人，这个等级时场上最常是这几个；暗的是手里还没有的")
        portraits = PortraitRow(icons, planner.snap, self.fillers, size=24, dimmed=set(self.fillers) - mine)
        team.addWidget(self.team, 0, Qt.AlignmentFlag.AlignVCenter)
        team.addWidget(portraits, 0, Qt.AlignmentFlag.AlignVCenter)
        team.addStretch(1)
        self.box.addLayout(team)
        self.keys = rich_label(card_keys_html(planner, hand, route, unlocked))
        self.box.addWidget(self.keys)
        self.augments = rich_label(card_augments_html(planner, hand, route))
        self.augments.setVisible(bool(self.augments.text()))
        self.box.addWidget(self.augments)
        for label in (self.why, self.keys, self.augments):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def card_title_html(route: Route, *, picked: bool) -> str:
    """picked：是首选。还没到这类阵容开始搭架子的回合时，写先照它走。"""
    if picked:
        what = span("照它搭" if route.ready else f"先照它走，{round_text(follow.OPEN[route.level][0])} 起认真搭", STAR, bold=True)
    else:
        what = dim("备选")
    return f"<b>{route.comp.name}</b>　{what}"


def card_why_html(planner: Planner, hand: Hand, route: Route) -> str:
    """手里的什么指着它，平时第几、同行让它变多少；手里的神器正合它用、合好的装备它用不上，也写。"""
    clues = dict(zip(follow.FACTORS, route.clues))
    items, mine = planner.snap.items, follow.held(hand)
    stay = [u for u in route.comp.units if u in mine]
    parts = [f"手里 {len(stay)} 个留到最后（{'、'.join(planner.snap.short_name(u) for u in stay)}）"] if stay else []
    if clues.get("海克斯和纹章"):
        parts.append(f"海克斯、纹章指着它 {clues['海克斯和纹章']:.0f} 样")
    crowd = "" if abs(route.crowd) < 0.05 else "，" + span(f"同行让它{'好' if route.crowd < 0 else '差'} {abs(route.crowd):.2f}", GOOD if route.crowd < 0 else WARN)
    strong = [i for i, n in hand.built.items() if n and i in items and items[i].kind in follow.ARTIFACTS and planner.lift(route.comp, i) >= STRONG]
    gear = "，" + span(f"有 {'、'.join(map(planner.snap.name, strong))}，强很多", GOOD) if strong else ""
    wasted = "、".join(map(planner.snap.name, dict.fromkeys(i for i, part in planner.wasted(route.comp, hand.built) if part >= USELESS)))
    return "，".join([*parts, dim(f"平时第 {route.comp.avg:.2f}")]) + crowd + gear + ("，" + span(f"合好的 {wasted} 它用不上", WARN) if wasted else "")


def card_keys_html(planner: Planner, hand: Hand, route: Route, unlocked: frozenset[str] = frozenset()) -> str:
    """每张关键牌追到的概率，有人抢的写大约几家。unlocked：知道已经解锁了的，不用再提醒。"""
    taken = {u: span(f"（约 {hand.rivals[u]:.0f} 家在抢）", WARN, size=11) for u in planner.crowded(hand)}
    parts = [f"{unit_html(planner.snap, k.key.unit)} {k.chance:.0%}{taken.get(k.key.unit, '')}" for k in route.keys]
    text = dim("追到的概率：") + "　".join(parts)
    for unit in (u for u in planner.locked(route.comp) if u not in unlocked):
        text += "<br>" + dim(f"{planner.snap.short_name(unit)} 要先解锁{'，得攒几回合' if planner.slow(unit) else ''}：{unlock_text(planner.snap, unit)}")
    return text


def card_augments_html(planner: Planner, hand: Hand, route: Route) -> str:
    """这条路要什么样的海克斯。最后一次选完就不写了。"""
    if hand.now > LAST:
        return ""
    kinds, names = wanted(planner, route)
    return dim(f"海克斯要{kinds}" + (f"；推荐 {'、'.join(names)}" if names else ""))


class RoutesPage(QWidget):
    open_comp = Signal(str)
    edit_items = Signal()
    _progress = Signal(object, int, int)
    _loaded = Signal(object, object, str)    # Snapshot, Planner, 要提醒的话
    _paired = Signal(object, object)         # 原来的 Planner, 换了搭配数据的
    _failed = Signal(object, str)

    def __init__(
        self, items: ItemsPage, icons: IconCache, *, client_factory: Callable[[], MetaTftClient] = CachingClient,
        load: Callable[..., tuple[Planner, str]] = load_planner, renew: Callable[[Planner], Planner | None] = renew_pairs,
    ) -> None:
        super().__init__()
        self.items = items
        self.icons = icons
        self._factory = client_factory
        self._load = load
        self._renew = renew
        self.snap: Snapshot | None = None
        self.planner: Planner | None = None
        self.advice: Advice | None = None
        self.note = ""
        self.copies: dict[str, int] = {}
        self.rivals: dict[str, int] = {}
        self._points: Mapping[str, Sequence[str]] = {}      # 海克斯、纹章指着谁
        self._loading: Snapshot | None = None
        self.tiles: list[HandTile] = []
        self.crowds: list[RivalButton] = []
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
        self.everything = QPushButton("全部英雄")
        self.everything.setObjectName("small")
        self.everything.setCheckable(True)
        self.everything.setToolTip(f"平时只列这个等级场上最常见的 {COMMON} 个，按下后全列出来")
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
        self.picker = AugmentPicker()
        inner.addWidget(self.picker)
        inner.addWidget(rich_label(dim("手里有谁：左键加一张，右键减一张；场上、备战席都算，两星算 3 张")))
        self.tile_box, self.flow = flow_box()
        inner.addWidget(self.tile_box)
        self.result = rich_label()
        inner.addWidget(self.result)
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.list.addStretch(1)
        inner.addLayout(self.list)
        self.crowd_note = rich_label(dim("同桌几家在抢：左键加一家，右键减一家；没点过的按平时算"))
        inner.addWidget(self.crowd_note)
        self.crowd_box, self.crowd_flow = flow_box(4)
        inner.addWidget(self.crowd_box)
        self.crowd_note.hide()
        self.crowd_box.hide()
        inner.addStretch(1)
        layout.addWidget(scroll(body), 1)

        self.edit.clicked.connect(lambda _c=False: self.edit_items.emit())
        self.clear.clicked.connect(self.clear_hand)
        self.rounds.idClicked.connect(lambda _i: self.refresh())
        self.everything.toggled.connect(lambda _on: self.refresh())
        self.retry.clicked.connect(self.load)
        self.items.changed.connect(self.refresh)
        self.picker.changed.connect(self.refresh)
        self._progress.connect(self._on_progress)
        self._loaded.connect(self._on_loaded)
        self._paired.connect(self._on_paired)
        self._failed.connect(self._on_failed)

    # ---- 数据 ----
    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        self._points = follow.pointers(snap)
        self.picker.set_snapshot(snap)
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
            try:
                paired = self._renew(planner)
            except Exception:  # noqa: BLE001 — 只是少一样参考，照样能用
                logger.warning("搭配数据没取下来", exc_info=True)
            else:
                if paired is not None:
                    self._paired.emit(planner, paired)

    def _on_progress(self, snap: Snapshot, done: int, total: int) -> None:
        if snap is self._loading and self.planner is None:
            self.status.setText(dim(f"正在下载每个阵容的详情 {done}/{total}…"))

    def _on_loaded(self, snap: Snapshot, planner: Planner, note: str) -> None:
        self._loading = None
        self.planner, self.note = planner, note
        if snap is not self.snap:   # 下载途中换了数据（换段位、每小时更新）
            self.load()
        self.refresh()

    def _on_paired(self, before: Planner, planner: Planner) -> None:
        if self.planner is before:
            self.planner = planner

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
        built, picked = self.items.built(), self.picker.picked
        toward, led = follow.pointed(self._points, picked, built, self.now)
        return Hand(built, self.items.have(), dict(self.copies) or None, dict(self.rivals), self.now,
                    augments=frozenset(picked), toward=toward, led=led)

    def clear_hand(self) -> None:
        """新的一局：手牌、同行、海克斯都清掉（装备在“装备”页清）。"""
        self.copies.clear()
        self.rivals.clear()
        self.picker.clear()
        self.refresh()

    def _step_copies(self, unit: str, delta: int) -> None:
        count = max(0, min(self.copies.get(unit, 0) + delta, MOST_COPIES))
        self._put(self.copies, unit, count or None)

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
        advice = self.advice = follow.follow(planner, hand)
        self._show_tiles(hand)
        notes = [self.note] if self.note else []
        if advice.doubted:
            notes.append(f"没列 {'、'.join(c.name for c in advice.doubted)}：tactics.tools 的平均名次比 MetaTFT 差 {DOUBT} 以上，两家对不上")
        self.status.setText("<br>".join(dim(n) for n in notes))
        self.status.setVisible(bool(notes))
        self.result.setText(f"<b>{follow.headline(advice)}</b>")
        old, self.crowds = self.crowds, []
        for unit in dict.fromkeys((*(k.unit for k in advice.units), *self.rivals)):           # 抢的人多了，那条路可能就不列了：点过的留着，好改回来
            button = RivalButton(snap.short_name(unit), unit, self.rivals.get(unit), planner.users(unit))
            button.stepped.connect(self._step_rivals)
            self.crowds.append(button)
        fill(self.crowd_box, self.crowd_flow, old, self.crowds)
        self.crowd_note.setVisible(bool(self.crowds))
        clear_rows(self.list)
        self.cards = []
        for route in advice.routes:
            card = RouteCard(self.icons, planner, hand, route, picked=route is advice.pick)
            card.clicked.connect(self.open_comp)
            self.list.insertWidget(self.list.count() - 1, card)
            self.cards.append(card)

    def _show_tiles(self, hand: Hand) -> None:
        """列哪些英雄只看回合，和点了谁没关系：点的时候格子才不会换位置。"""
        planner = self.planner
        if self.everything.isChecked():
            units = {u.id for u in planner.snap.units.values() if u.traits and 1 <= u.cost <= 5}
        else:
            units = {*follow.common(planner, Hand(now=hand.now), COMMON), *self.copies}
        order = sorted(units, key=lambda u: (planner.snap.unit_cost(u), u))
        if [t.unit_id for t in self.tiles] != order:
            old, self.tiles = self.tiles, [HandTile(self.icons, planner.snap, unit) for unit in order]
            for tile in self.tiles:
                tile.stepped.connect(self._step_copies)
            fill(self.tile_box, self.flow, old, self.tiles)
        for tile in self.tiles:
            tile.set_copies(self.copies.get(tile.unit_id, 0))

    def text(self) -> str:
        """这一页现在显示的文字（测试用）。"""
        labels = [self.status, self.result] + [x for c in self.cards for x in (c.label, c.why, c.team, c.keys, c.augments)]
        return "\n".join(label.text() for label in labels if not label.isHidden())
