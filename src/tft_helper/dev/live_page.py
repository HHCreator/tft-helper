"""小窗的“实时”页（开发者功能）：正在打的这一局，现在该留意什么，手里的东西最指着哪三条路。

认画面在 watch.py，排路和提醒在 coach.py（后面还有 economy.py、lineup.py、picks.py、gear.py、smeech.py、rivals.py、tips.py），写成话在 wording.py，
这里只管显示，从上往下是：

- 现在的局面：第几回合、几级、多少金币、血量、连赢（连输）几回合。小窗盖住了哪样，也写在这里；
- 正在几选一时，每张海克斯（锻造器里的每件装备）好在哪、选哪张；
- 首选哪条路、为什么：换过的写哪回合换的；看过别人的棋盘以后，写它的主 C、主坦有几家在用；
- 这回合升不升级、搜不搜牌、留几块钱；
- 不套哪个阵容，手里的牌现在怎么组最能打（要换上的点个绿点），先换谁、好在哪；再来哪张最好，备战席上留谁；
- 现在该留意的别的事，急的在前；
- 打开了“另外推荐开史密奇、吃合奏”的（guests.py）：这几样现在怎么弄，手里还没有的人点个绿点；
- 打完野怪到几-1 时，几条路并排比：能合的核心装备、场上留得下几个、主 C 凑得齐的机会、最晚哪回合转；
- 三条路，和“选路”页的一样：三条一直都列着，首选只是现在最合的一条。

⋯ 菜单里可以关掉。也能挑一局认过的录像当正在打的放（replay.py），看看它每个时候会怎么说。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tft_helper.dev import follow, wording
from tft_helper.dev.coach import View
from tft_helper.dev.collab import Met
from tft_helper.dev.journal import Journal
from tft_helper.dev.replay import Replay
from tft_helper.dev.routes import Planner, round_text
from tft_helper.dev.routes_page import RouteCard, RoutesPage, card_augments_html, card_keys_html, card_why_html, flow_box
from tft_helper.dev.shop import ShopView
from tft_helper.dev.shop_marks import ShopFeature
from tft_helper.dev.tips import Scene, Tip, Weighing
from tft_helper.dev.watch import NOTE_WATCHING, LiveView, LiveWatcher
from tft_helper.data.snapshot import Snapshot
from tft_helper.settings import dev_dir
from tft_helper.ui.icons import IconCache
from tft_helper.ui.live import ScreenWorker
from tft_helper.ui.overlay import Overlay, clear_rows, rich_label, scroll
from tft_helper.ui.theme import DIM, GOOD, LINK, STAR, TEXT, WARN, dim, e, span
from tft_helper.ui.widgets import ItemTile, PortraitRow
from tft_helper.vision.screen import Rect, window_rect
from tft_helper.vod.store import READINGS

SETTING, GUESTS = "live_advice", "live_guests"
RETRY_MS = 30_000                        # 阵容详情没下载下来，隔这么久再试一次
KIND_COLORS = {"买": GOOD, "换下": LINK, "解锁": "#dc96ff", "选秀": STAR, "合装备": "#62b0f5", "缺": WARN, "给谁带": "#62b0f5", "攒钱": GOOD, "搜牌": WARN, wording.TEAM: GOOD, "最该找": STAR, "备战席": DIM,
               "升级": "#4da3ff", "场上": LINK, "交装备": "#62b0f5", "同行": "#ff9f43", "合奏": "#19e3ff", "史密奇": "#dc96ff", "后期": STAR}
MOST_PICTURES = 3                        # 一句提醒前面最多画几个图标
WAITING = "进了对局会自己开始看：前三条路从 2-1 起列，要开着游戏的“窗口化”。"


def situation_html(view: View, planner: Planner | None = None) -> str:
    """现在的局面写成一行，场上的临时主 C、主坦写在下面。"""
    now, stand = view.now, view.stand
    if now is None:
        return ""
    parts = [f"{now.level} 级" if now.level else "", f"{now.gold} 块" if now.gold is not None else "",
             f"血 {now.health}" if now.health is not None else ""]
    if now.streak:
        parts.append(span(f"连{'赢' if now.streak > 0 else '输'} {abs(now.streak)}", GOOD if now.streak > 0 else WARN))
    leads = "，".join(f"{what} {e(planner.name(u))}" for what, u in (("主 C", stand.carry), ("主坦", stand.tank)) if u) if stand and planner else ""
    return f"<b>{now.stage}</b>　" + "　".join(p for p in parts if p) + (f"<br>{dim(f'场上临时{leads}')}" if leads else "")


def pick_html(view: View) -> str:
    """首选哪条，为什么。"""
    if view.now is None or view.now.over:
        return ""
    if view.pick is None:
        return dim("手里还没什么，看不出往哪走。")
    fresh = view.since == round_text(view.now.hand.now)
    since = "" if not view.since else f"，{view.since} 起" if not fresh else ""
    return f"首选 {span(e(view.pick.comp.name), STAR, bold=True)}{dim(since)}" + (f"：{e(view.why)}" if view.why else "")


def choice_html(view: View, snap: Snapshot) -> str:
    """正在几选一：每张好在哪，最合的那张打星；海克斯还没换过、又不打算选的，先换一张看看。"""
    choice = view.choice
    if choice is None:
        return ""
    rows = []
    for card in choice.cards:
        best, tier = card.id == choice.best, snap.tier(card.id)
        kinds = snap.augments[card.id].kinds[:1] if card.id in snap.augments else ()
        what = "、".join(x for x in (f"{tier} 档" if tier else "", *kinds) if x)
        rows.append(("★ " if best else "　 ") + span(e(snap.name(card.id)), STAR if best else TEXT, bold=best) + dim(f"（{what}）" if what else "") + f"：{e(card.text)}")
    swap = "、".join(e(snap.name(a)) for a in choice.swap)
    return span(choice.kind, "#dc96ff", bold=True) + dim("　照现在列着的几条路和局面比的") + "".join(f"<br>{row}" for row in rows) + (f"<br>{dim(f'还能换的先换一张看看：{swap}')}" if swap else "")


def weighing_html(titles: dict[str, str], rows: Sequence[Weighing], name: Callable[[str], str]) -> str:
    """打完野怪：几条路并排比，每样里最好的标绿。"""
    if not rows:
        return ""

    def line(title: str, cells: Sequence[str], worth: Sequence[float] | None = None) -> str:
        best = max(worth) if worth and len(set(worth)) > 1 else None
        marked = [f"<span style='color:{GOOD}'>{c}</span>" if best is not None and worth[k] == best else c for k, c in enumerate(cells)]
        return f"<tr><td width='16%'>{dim(title)}</td>" + "".join(f"<td width='{84 // len(rows)}%'>{c}</td>" for c in marked) + "</tr>"

    def items(w: Weighing) -> str:
        return f"{len(w.items)} 件" + "".join(f"<br>{dim(name(i), 10)}" for i in w.items)

    def carry(w: Weighing) -> str:
        if not w.carry:
            return dim("不用追")
        chance = "" if w.chance is None else f"<br>{dim(f'大约 {w.chance:.0%}', 10)}"
        return f"{name(w.carry)} {w.have}/{w.need} 张{chance}"

    sealed = [f"等{'、'.join(map(name, w.sealed))}" if w.sealed else dim("都有") for w in rows]
    out = [
        line("", [f"<b>{e(titles[w.route.comp.id])}</b>" for w in rows]),
        line("装备", [items(w) for w in rows], [len(w.items) for w in rows]),
        line("留得下", [f"{len(w.stay)}/{w.on}" for w in rows], [len(w.stay) for w in rows]),
        line("主 C", [carry(w) for w in rows], [w.chance if w.chance is not None else -1.0 for w in rows]),
        line("最晚转", ["不限" if w.latest[0] >= 9 else round_text(w.latest) for w in rows]),
    ]
    if any(w.sealed for w in rows):
        out.append(line("解锁", sealed))
    return f"<table cellspacing='0' cellpadding='3' width='100%'>{''.join(out)}</table>"


class TipRow(QWidget):
    """一句提醒：前面画着说的是谁、哪件装备。"""

    def __init__(self, icons: IconCache, planner: Planner, tip: Tip) -> None:
        super().__init__()
        self.tip = tip
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for item in tip.items[:MOST_PICTURES]:
            row.addWidget(ItemTile(icons, planner.snap, item, size=22), 0, Qt.AlignmentFlag.AlignTop)
        units = [u for u in tip.units if u in planner.snap.units][:MOST_PICTURES - len(tip.items[:MOST_PICTURES - 1])]
        if units:
            icons.prefetch(units)
            row.addWidget(PortraitRow(icons, planner.snap, units, size=22), 0, Qt.AlignmentFlag.AlignTop)
        self.label = rich_label(f"{span(tip.kind, KIND_COLORS.get(tip.kind, LINK), bold=True)}　{e(tip.text)}")
        row.addWidget(self.label, 1)


class TeamRow(QWidget):
    """一句话下面画一整行头像，不在 board 里的点个绿点：手里最能打的一套，点的是现在不在场上的。"""

    def __init__(self, icons: IconCache, planner: Planner, tip: Tip, board: Sequence[str]) -> None:
        super().__init__()
        self.tip = tip
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self.label = rich_label(f"{span(tip.kind, KIND_COLORS.get(tip.kind, LINK), bold=True)}　{e(tip.text)}")
        column.addWidget(self.label)
        icons.prefetch(tip.units)
        self.team = PortraitRow(icons, planner.snap, tip.units, size=26, marked=set(tip.units) - set(board))
        column.addWidget(self.team)


class LivePage(QWidget):
    open_comp = Signal(str)

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.live = LiveView()
        self.plans: list[TipRow | TeamRow] = []  # 升级、搜牌，手里的牌怎么组、场上换谁
        self.tips: list[TipRow] = []
        self.guests: list[TipRow | TeamRow] = []         # 另外说的：开史密奇、吃合奏
        self.cards: list[RouteCard] = []
        self._shown: dict[str, Any] = {}         # 每一块现在显示的是照什么画的：没变的不重画，不然滚动、悬停都会断
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        self.now = rich_label()
        self.note = rich_label()
        self.note.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.now, 3)
        head.addWidget(self.note, 2)
        layout.addLayout(head)
        self.controls, flow = flow_box(4)        # 放录像时的几个按钮
        self.buttons = {name: QPushButton(text) for name, text in (("pause", "暂停"), ("faster", "快一点"), ("skip", "下一回合"), ("game", "下一局"), ("stop", "不放了"))}
        for button in self.buttons.values():
            button.setObjectName("small")
            flow.addWidget(button)
        self.controls.hide()
        layout.addWidget(self.controls)
        self.lost = rich_label()
        layout.addWidget(self.lost)
        body = QWidget()
        inner = QVBoxLayout(body)
        inner.setContentsMargins(0, 0, 6, 0)
        inner.setSpacing(6)
        self.after = rich_label()
        inner.addWidget(self.after)
        self.choice = rich_label()
        inner.addWidget(self.choice)
        self.pick = rich_label()
        inner.addWidget(self.pick)
        self.crowd = rich_label()
        inner.addWidget(self.crowd)
        self.plan_list, self.tip_list, self.guest_list = QVBoxLayout(), QVBoxLayout(), QVBoxLayout()
        for rows in (self.plan_list, self.tip_list, self.guest_list):
            rows.setSpacing(5)
            rows.addStretch(0)
            inner.addLayout(rows)
        self.weighing = rich_label()
        inner.addWidget(self.weighing)
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.list.addStretch(1)
        inner.addLayout(self.list)
        inner.addStretch(1)
        layout.addWidget(scroll(body), 1)
        self.set_view(self.live)

    def set_view(self, live: LiveView) -> None:
        self.live = live
        view, planner = live.view, live.planner
        _put(self.now, situation_html(view, planner))
        watching = live.note == NOTE_WATCHING
        _put(self.note, span(f"● {live.note}", GOOD, size=10) if watching else dim(live.note, 10))
        _put(self.lost, span(f"小窗盖住了{'、'.join(live.lost)}，看不到：挪开一点。", WARN, size=11) if live.lost and watching else "")
        waiting = view.now is None and not live.after
        _put(self.after, "<br>".join(e(line) for line in live.after) if live.after else dim(WAITING) if waiting else "")
        _put(self.choice, choice_html(view, planner.snap) if planner else "")
        _put(self.pick, pick_html(view))
        crowd = wording.crowd(planner, view) if planner else ""
        _put(self.crowd, f"{span('同行', KIND_COLORS['同行'], bold=True)}　{e(crowd)}" if crowd else "")
        plans = wording.plans(planner, view) if planner else ()
        board = view.now.board if view.now else ()
        self._fill("plans", (plans, planner, board), self.plan_list, self.plans,
                   lambda: [TeamRow(self.icons, planner, tip, board) if tip.kind == wording.TEAM and tip.units else TipRow(self.icons, planner, tip) for tip in plans])
        self._fill("tips", (view.tips, planner), self.tip_list, self.tips, lambda: [TipRow(self.icons, planner, tip) for tip in view.tips])
        mine = follow.held(view.now.hand) if view.guests else frozenset()
        self._fill("guests", (view.guests, planner, mine if view.guests else None), self.guest_list, self.guests,
                   lambda: [(TeamRow(self.icons, planner, tip, mine) if len(tip.units) > MOST_PICTURES else TipRow(self.icons, planner, tip)) for tip in view.guests])
        if self._changed("weighing", (view.weighing, planner)):
            titles = Scene(planner, view.now, view.routes).titles if view.weighing else {}
            _put(self.weighing, weighing_html(titles, view.weighing, planner.name if planner else str))
        self._fill("cards", self._looks(view, planner), self.list, self.cards, lambda: self._cards(view, planner))

    def _changed(self, name: str, of: Any) -> bool:
        if name in self._shown and self._shown[name] == of:
            return False
        self._shown[name] = of
        return True

    def _fill(self, name: str, of: Any, layout: QVBoxLayout, shown: list, make: Callable[[], list]) -> None:
        if not self._changed(name, of):
            return
        clear_rows(layout)
        shown[:] = make()
        for widget in shown:
            layout.insertWidget(layout.count() - 1, widget)

    def _looks(self, view: View, planner: Planner | None) -> Any:
        """三张卡片照什么画的。"""
        if planner is None or view.now is None:
            return None
        hand = view.now.hand
        mine = follow.held(hand)
        return planner, [(r.comp.id, r.items, r.ready, card_why_html(planner, hand, r), card_keys_html(planner, hand, r, view.now.unlocked), card_augments_html(planner, hand, r),
                          [(u, u in mine) for u in follow.fillers(planner, hand, r.comp)]) for r in view.routes]

    def _cards(self, view: View, planner: Planner | None) -> list[RouteCard]:
        if planner is None or view.now is None:
            return []
        cards = [RouteCard(self.icons, planner, view.now.hand, route, picked=route is view.pick, unlocked=view.now.unlocked) for route in view.routes]
        for card in cards:
            self.icons.prefetch(list(card.fillers))
            card.clicked.connect(self.open_comp)
        return cards

    def text(self) -> str:
        """这一页现在显示的文字（测试用）。"""
        labels = [self.now, self.note, self.lost, self.after, self.choice, self.pick, self.crowd, *(t.label for t in (*self.plans, *self.tips, *self.guests)),
                  self.weighing, *(x for c in self.cards for x in (c.label, c.why, c.team, c.keys, c.augments))]
        return "\n".join(label.text() for label in labels if not label.isHidden())


def _put(label: QLabel, html: str) -> None:
    """空的不占地方。"""
    if label.text() != html:
        label.setText(html)
    label.setVisible(bool(html))


# ---- 接到小窗上 ----------------------------------------------------------------


class LiveWorker(ScreenWorker):
    """在后台线程里看画面（或者放录像），changed 带的是 LiveView。"""

    def __init__(self, planner: Callable[[], Planner | None], covers: Callable[[], Sequence[Rect]],
                 make_watcher: Callable[..., LiveWatcher] = LiveWatcher) -> None:
        super().__init__(self._make_one, LiveView, "tft-dev-live")
        self.planner = planner
        self.tape: Path | None = None            # 放哪个录像；空的就是看游戏画面
        self.guests = False                      # 要不要另外推荐开史密奇、吃合奏
        self.shop: Callable[[], ShopView] = ShopView         # 购买框里认到的
        self._covers, self._make_watcher = covers, make_watcher

    def _make_one(self) -> Any:
        if self.tape is not None:
            return Replay(self.tape, self.planner, met=lambda: Met() if self.guests else None)         # 录像里只看得到羁绊栏
        return self._make_watcher(self.planner, met=self._met, covers=self._covers, journal=Journal(dev_dir() / "live"))

    def _met(self) -> Met | None:
        """购买框里见过的合奏；没打开选项是 None。后台线程里调用。"""
        view = self.shop()
        return Met(view.collab, view.groups) if self.guests else None


class LiveFeature(QObject):
    """⋯ 菜单里的开关（默认开，关了会记住）、后台线程和“实时”页。阵容详情和“选路”页用同一份。"""

    def __init__(self, window: Overlay, routes: RoutesPage, shop: ShopFeature, worker: LiveWorker | None = None) -> None:
        super().__init__(window)
        self.window, self.routes, self.shop = window, routes, shop
        self.hwnd = int(window.winId())
        self.worker = worker or LiveWorker(lambda: routes.planner, self._covers)
        self.worker.shop = lambda: shop.worker.view
        self.page = LivePage(window.icons)
        self.tab = window.add_page("实时", self.page)
        self._told: tuple = ()                   # 上一次看这一页时首选和提醒是什么：变了就在标签上点一下
        self.action = QAction("实时建议：自己看对局画面（开发者）", window.menu)
        self.action.setCheckable(True)
        self.action.setChecked(bool(window.settings.get(SETTING, True)))
        self.action.toggled.connect(self._toggled)
        self.guest_action = QAction("实时建议里另外推荐开史密奇、吃合奏（开发者）", window.menu)
        self.guest_action.setCheckable(True)
        self.guest_action.setChecked(bool(window.settings.get(GUESTS, False)))
        self.guest_action.toggled.connect(lambda on: (window.settings.set(GUESTS, on), self._ask_shop()))
        self.replay_action = QAction("放一局认过的录像…（开发者）", window.menu)
        self.replay_action.triggered.connect(lambda _c=False: self.choose())
        actions = window.menu.actions()
        before = actions[actions.index(window.dev_action) + 1]
        for action in (self.action, self.guest_action, self.replay_action):
            window.menu.insertAction(before, action)
        self.worker.changed.connect(self._show)
        self.page.open_comp.connect(window.open_comp)
        window.pages.currentChanged.connect(lambda _i: self._mark())
        for name in ("pause", "faster", "skip", "game"):
            self.page.buttons[name].clicked.connect(lambda _c=False, name=name: self._control(name))
        self.page.buttons["stop"].clicked.connect(lambda _c=False: self.play(None))
        self.retry = QTimer(self)
        self.retry.setInterval(RETRY_MS)
        self.retry.timeout.connect(self._need_routes)
        window.store.loaded.connect(self._loaded)
        self._ask_shop()
        self._show(self.worker.view)

    def _ask_shop(self) -> None:
        """要不要另外推荐开史密奇、吃合奏。合奏是哪几个得看购买框，标记关着也要看。"""
        self.worker.guests = self.guest_action.isChecked()
        self.shop.want(self.worker.guests and self.action.isChecked())

    def _covers(self) -> list[Rect]:
        """小窗在屏幕上的位置。后台线程里调用。"""
        found = window_rect(self.hwnd)
        return [found] if found is not None else []

    def _loaded(self, _snap: object) -> None:
        if self.action.isChecked():
            self._start()

    def _start(self) -> None:
        self.retry.start()
        self._need_routes()
        self.worker.start()

    def _need_routes(self) -> None:
        """阵容详情平时打开“选路”页才下载：要实时看就先下好。已经有了、正在下载时什么都不做。"""
        if self.action.isChecked() or self.worker.tape is not None:
            self.routes.load()

    def _toggled(self, on: bool) -> None:
        self.window.settings.set(SETTING, on)
        self._ask_shop()
        if not on:
            self.worker.stop()
            self.worker.tape = None
            self.retry.stop()
        elif self.window.store.snapshot is not None:
            self._start()
        self._show(self.worker.view)

    # ---- 放录像 ----

    def choose(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self.window, "挑一局认过的录像", "", f"录像的读数 (*{READINGS})")
        if name:
            self.play(Path(name))

    def play(self, tape: Path | None) -> None:
        """把这个录像当正在打的放；None 是不放了，回去看游戏画面。"""
        self.worker.stop()
        self.worker.tape = tape
        self.page.controls.setVisible(tape is not None)
        if tape is not None or self.action.isChecked():
            self._start()
        if tape is not None:
            self.window.show_tab(self.tab)

    def _control(self, name: str) -> None:
        watcher = self.worker.watcher
        if isinstance(watcher, Replay):
            watcher.press(name)
            self.page.buttons["pause"].setText("接着放" if watcher.paused else "暂停")

    # ---- 显示 ----

    def _show(self, live: LiveView) -> None:
        on = self.action.isChecked() or self.worker.tape is not None
        self.page.set_view(live if on else LiveView(note="在 ⋯ 菜单里关掉了。"))
        self._mark()

    def _mark(self) -> None:
        """有新的首选、新的提醒，又没在看这一页：标签上加个圆点。"""
        now = wording.about(self.page.live.view)
        if self.window.pages.currentIndex() == self.tab:
            self._told = now
        new = now != self._told and any(now)
        self.window.tab_buttons[self.tab].setText("实时 ●" if new else "实时")

    def close(self) -> None:
        self.retry.stop()
        if self.worker.running:
            self.worker.stop(timeout=2.0)
