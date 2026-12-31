"""盯着正在打的这一局（开发者功能）：隔一会儿截一次整个游戏窗口，认出来的交给 coach.py 排路、写提醒。

- 只看屏幕。截图和别的开发者功能一样（vision/screen.py），不碰游戏进程，不给游戏发消息；
- 怎么认和认录像一模一样（vod/reader.py 的 Scanner）：拿录像考出来是什么样，对局里就是什么样。认录像的包平时只处理录好的文件，
  只有这里（开发者功能打开时）把它接到正在打的对局上；
- 我们自己的小窗盖着的地方涂黑再认，免得把小窗上的字当成游戏里的。盖住了哪几样写在 LiveView.lost 里，好叫人挪开；
- 局面变了，过 SETTLE_S 秒才算一次（一回合开始时回合数、金币、商店、等级不是一起变的），最多每 EVERY_S 秒算一次；
- 认出来的和说过的话记在自己的电脑上（journal.py）。

截图、认字、排路都在调用 poll() 的那个线程里做，界面不会卡。
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable

import numpy as np

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.coach import Coach, View
from tft_helper.dev.collab import Met
from tft_helper.dev.journal import Journal, Slow
from tft_helper.dev.routes import Planner
from tft_helper.dev.shop import MIN_HEIGHT, NOTE_OLD_CLIENT, NOTE_SMALL, NoPicture
from tft_helper.dev.shopbar import CARD_W, SHOP_NAME, SHOP_PITCH, SHOP_SLOTS, SHOP_X0, STAGE, Box
from tft_helper.kit.cache import cache_dir
from tft_helper.vision.ocr import OcrEngine, OcrUnavailable, create_engine, release_engine
from tft_helper.vision.screen import BLANK_MAX, CLIENT_TFT, GameWindow, Rect, ScreenGrabber, find_game_window, make_grabber
from tft_helper.vision.watcher import NOTE_BACKGROUND, NOTE_BLANK, NOTE_NO_WINDOW, RELEASE_S
from tft_helper.vod.hud import (
    BENCH_PITCH,
    BENCH_SLOTS,
    BENCH_X,
    BENCH_Y0,
    GOLD,
    HEALTH,
    HEALTH_PITCH,
    LEVEL,
    PLAYERS,
    TRAITS,
    Frame,
    Hud,
    find_bar,
)
from tft_helper.vod.icons import (
    RESULT_FACE,
    TEAM_FACE,
    WORN_ITEM,
    AugmentIcons,
    IconFiles,
    ItemIcons,
    UnitIcons,
    http_fetch,
    item_order,
)
from tft_helper.vod.game import QUIET
from tft_helper.vod.reader import HudReader, Names, Reading, Scanner, calibrate
from tft_helper.vod.text import TextReader

logger = logging.getLogger(__name__)

SETTLE_S, EVERY_S = 0.5, 1.0            # 局面变了过多久算；最快隔多久算一次
RELOOK_S = 5.0                          # 没看出变化，也隔这么久重算一次
AIM_S, AIM_FRAMES = 0.5, 4              # 还没找到底部那一条时，隔多久找一次；拿最近几张一起对
AWAY_S, BACK_S = 1.0, 0.5               # 没有窗口、游戏在后台时，隔多久看一眼
IDLE_S, IDLE_AFTER_S = 2.0, 120.0       # 这么久没看见自己的购买框（在大厅，或者出局以后看别人打）：看得慢一点
REST, LEAST_S = 0.5, 0.03               # 看一眼花了多久，至少歇它的几成；最少歇多久
GAP_S = 3.0                             # 两眼隔得比这还久，中间是切出去了，没在看
BENCH_HALF = 20                         # 装备栏一格的一半
WAITS = 5000                            # 最多记这么多次等了几秒
SLOW_S = 1.0                            # 看一眼花了这么久，或者说好的时间过了这么久才看，算慢
LOOK_S = 0.15                           # 一眼最多花这么久：回合数、商店、金币每一眼都看，别的超了就留到下一眼（vod/reader.py）

NOTE_WATCHING = "正在看"
NOTE_IDLE = "没在对局里"
NOTE_AIMING = "正在找购买框…（要看得见商店里的三张牌以上）"
NOTE_NO_DATA = "阵容详情还没下载好"
NOTE_ICONS = "正在准备装备、海克斯、英雄的图标（第一次要下载十几秒）…"

# 小窗盖住了哪一块，就看不到什么
PARTS: tuple[tuple[str, Box], ...] = (
    ("回合数", STAGE),
    ("羁绊", TRAITS),
    ("装备栏", Box(BENCH_X - BENCH_HALF, BENCH_Y0 - BENCH_HALF, BENCH_X + BENCH_HALF, BENCH_Y0 + (BENCH_SLOTS - 1) * BENCH_PITCH + BENCH_HALF, "left")),
    ("等级和金币", Box(LEVEL.x0, LEVEL.y0, GOLD.x1, GOLD.y1, "bar")),
    ("购买框", Box(SHOP_X0, SHOP_NAME.y0, SHOP_X0 + (SHOP_SLOTS - 1) * SHOP_PITCH + CARD_W, SHOP_NAME.y1, "bar")),
    ("血量", Box(HEALTH.x0, HEALTH.y0, HEALTH.x1, HEALTH.y1 + (PLAYERS - 1) * HEALTH_PITCH, "right")),
)

Spot = tuple[int, int, int, int]        # 画面里的一块：左、上、右、下（像素）


@dataclass(frozen=True)
class LiveView:
    """小窗“实时”页要的。"""

    view: View = View()
    note: str = ""                       # 看得怎么样：正在看、没找到窗口……
    lost: tuple[str, ...] = ()           # 小窗盖着、所以看不到的
    after: tuple[str, ...] = ()          # 打完以后的几句：第几名，每个定阵点列没列中
    planner: Planner | None = field(default=None, compare=False)         # view 是照哪份数据算的
    next_poll: float = field(default=AWAY_S, compare=False)              # 隔几秒再看下一眼


def in_english(snap: Snapshot) -> Snapshot:
    """同一份数据，名字换成英文的：认英文客户端用。"""
    tables = {name: {k: replace(v, name=snap.en_names.get(k, v.name)) for k, v in getattr(snap, name).items()}
              for name in ("units", "traits", "items", "augments")}
    return replace(snap, lang="en_us", **tables)


def covered(hud: Hud, frame: Frame, holes: Iterable[Spot]) -> tuple[str, ...]:
    """画面里这几块看不见（holes）时，哪几样东西读不到。"""
    holes = list(holes)

    def hit(box: Box) -> bool:
        x0, y0, x1, y1 = hud.where(frame, box)
        return any(a < x1 and x0 < c and b < y1 and y0 < d for a, b, c, d in holes)

    return tuple(name for name, box in PARTS if hit(box))


@dataclass(frozen=True)
class Kit:
    """认画面要用的名字表和图标，照一份数据做的。"""

    names: tuple[Names, ...]             # 中文、英文
    items: ItemIcons | None
    augments: AugmentIcons | None
    faces: UnitIcons | None              # 结算页上的头像
    worn: ItemIcons | None               # 头像下面带着的装备
    team: UnitIcons | None               # 伤害统计里的头像

    @classmethod
    def load(cls, snap: Snapshot, files: IconFiles) -> "Kit":
        names = [Names(snap)] + ([Names(in_english(snap))] if snap.en_names else [])
        pictures = files.load("items", item_order({i.id: i.kind for i in snap.items.values()}))
        faces, augments = files.load("champions", names[0].table.units), files.load("augments", snap.augments)
        return cls(
            tuple(names), ItemIcons(pictures) if pictures else None, AugmentIcons(augments) if augments else None,
            UnitIcons(faces, RESULT_FACE) if faces else None, ItemIcons(pictures, WORN_ITEM) if pictures else None,
            UnitIcons(faces, TEAM_FACE) if faces else None)

    def reader(self, names: Names, text: TextReader, hud: Hud) -> HudReader:
        return HudReader(names, text, hud, self.items, self.augments, self.faces, self.worn, self.team)


class LiveWatcher:
    """隔一会儿 poll() 一次，返回 LiveView。"""

    def __init__(
        self,
        planner: Callable[[], Planner | None],
        *,
        met: Callable[[], Met | None] = lambda: None,
        covers: Callable[[], Iterable[Rect]] = tuple,
        find_window: Callable[[], GameWindow | None] = find_game_window,
        make_grabber: Callable[[], ScreenGrabber] = make_grabber,
        make_engine: Callable[[], OcrEngine] = create_engine,
        files: IconFiles | None = None,
        journal: Journal | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """planner：选路要用的数据，还没下载好时返回 None。met：要不要另外推荐开史密奇、吃合奏，见 coach.Coach。covers：我们自己的窗口在屏幕上的哪几块。"""
        self._planner, self._met = planner, met
        self._covers = covers
        self._find_window = find_window
        self._make_grabber = make_grabber
        self._make_engine = make_engine
        self._files = files or IconFiles(cache_dir() / "icons", http_fetch())
        self._clock = clock
        self._began = clock()
        self.journal = journal or Journal()
        self._grabber: ScreenGrabber | None = None
        self._text: TextReader | None = None
        self._text_error = ""
        self._gone_at: float | None = None              # 游戏窗口什么时候不见的

        self._kit: Kit | None = None
        self._kit_of: tuple[str, str] | None = None     # 图标是照哪个赛季、哪个版本准备的
        self._size: tuple[int, int] | None = None
        self._frames: deque[Frame] = deque(maxlen=AIM_FRAMES)
        self._hud: Hud | None = None
        self._lang = 0                                  # 客户端是哪种语言：Kit.names 的第几个
        self._scanner: Scanner | None = None

        self._coach: Coach | None = None
        self._view = View()
        self._after: tuple[str, ...] = ()
        self._lost: tuple[str, ...] = ()
        self._holes: list[Spot] = []
        self._due: float | None = None                  # 几点该重新算
        self._looked = float("-inf")                    # 上一次几点算的
        self._shown_at = 0.0                            # 最后一次看见自己的购买框
        self._seen_at = 0.0                             # 上一眼是几点看的
        self._missing = 0.0                             # 一直在看，却看不见自己的购买框，有几秒了
        self._fresh: float | None = None                # 还没算进去的读数里，最早那条是几点的
        self._next = 0.0                                # 说好几点看下一眼
        self._ours = time.process_time()                # 看完上一眼时，整个程序一共用了多少 CPU
        self._steps: dict[str, float] = {}              # 这一眼里每一步花了几秒
        self._step_at = 0.0
        self._note = ""
        self.looks = 0                                  # 算过几次（测试、诊断用，下面这个也是）
        self.waits: deque[float] = deque(maxlen=WAITS)  # 每次算完时，最早那条新读数等了几秒

    # ---- 每次轮询 ----

    def poll(self) -> LiveView:
        """看一眼。晚了、慢了，或者说的话变了（切出去了、找不到窗口），都记下来，过后查得出哪段没看到、为什么。"""
        t, own, ours = self._now(), time.thread_time(), time.process_time()
        late, before = t - self._next, ours - self._ours
        self._steps, self._step_at = {}, t
        live = self._watch(t)
        now, self._ours = self._now(), time.process_time()
        if max(late, now - t) >= SLOW_S:
            self.journal.slow.append(Slow(t, max(0.0, late), before, now - t, time.thread_time() - own, self._ours - ours, self._steps))
        if live.note != self._note:
            self._note = live.note
            self.journal.notes.append((t, live.note))
        self._next = now + live.next_poll
        return live

    def _step(self, name: str) -> None:
        """这一步做完了：从上一步做完到现在花了几秒。"""
        now = self._now()
        self._steps[name], self._step_at = round(now - self._step_at, 2), now

    def _watch(self, t: float) -> LiveView:
        window = self._find_window()
        if window is None:
            if self._gone_at is None:
                self._gone_at = t
            elif t - self._gone_at >= RELEASE_S:
                self._release()
            return self._say(NOTE_NO_WINDOW, AWAY_S)
        self._gone_at = None
        if window.client != CLIENT_TFT:
            return self._say(NOTE_OLD_CLIENT, AWAY_S)
        if not window.foreground:
            return self._say(NOTE_BACKGROUND, BACK_S)
        if window.rect.height < MIN_HEIGHT:
            return self._say(NOTE_SMALL, AWAY_S)
        planner = self._planner()
        if planner is None:
            return self._say(NOTE_NO_DATA, AWAY_S)
        waiting = self._prepare(planner)
        self._step("准备")
        if waiting:
            return self._say(waiting, LEAST_S if waiting == NOTE_ICONS else AWAY_S)
        try:
            frame = self._take(window.rect, t)
        except NoPicture as exc:
            return self._say(f"截图失败：{exc}", AWAY_S)
        self._step("截图")
        if int(frame.image[::8, ::8].max()) <= BLANK_MAX:
            return self._say(NOTE_BLANK, AWAY_S)
        self._lost = covered(self._hud or Hud(), frame, self._holes)
        if not self._aim(frame):
            return self._say(NOTE_AIMING, AIM_S)
        wait = self._scanner.feed(frame)
        self._step("认")
        self._missing += min(t - self._seen_at, GAP_S)
        self._seen_at = t
        if self._scanner.showing:
            self._shown_at, self._missing = t, 0.0
        idle = t - self._shown_at > IDLE_AFTER_S
        self._look(t)
        self._step("算")
        now = self._now()
        until = t + (IDLE_S if idle else wait)
        if self._due is not None:
            until = min(until, self._due)
        return self._say(NOTE_IDLE if idle else NOTE_WATCHING, max(until - now, REST * (now - t), LEAST_S))

    def _now(self) -> float:
        """从开始看算起几秒：存下来的读数和录像的一样，从 0 起。"""
        return self._clock() - self._began

    def _say(self, note: str, next_poll: float) -> LiveView:
        return LiveView(self._view, note, self._lost, self._after, self._coach.planner if self._coach else None, next_poll)

    # ---- 要用的东西 ----

    def _prepare(self, planner: Planner) -> str:
        """名字表、图标、文字识别都准备好了是空的，不然是还差什么。"""
        if self._coach is None:
            self._coach = Coach(planner)
        elif self._coach.planner is not planner:
            self._coach.renew(planner)
        of = (planner.snap.tft_set, planner.snap.patch)
        if self._kit_of != of:
            self._kit_of, self._kit = of, None
            return NOTE_ICONS                       # 先说一声再下载：这一下会停十几秒
        if self._kit is None:
            self._kit = Kit.load(planner.snap, self._files)
            self._frames.clear()
            self._hud = None                        # 名字表换了：重新对一次
        if self._text is None and not self._text_error:
            try:
                self._text = TextReader(self._make_engine())
            except OcrUnavailable as exc:
                self._text_error = f"文字识别不可用：{exc}"
                logger.warning(self._text_error)
        return self._text_error

    def _take(self, game: Rect, t: float) -> Frame:
        """截整个游戏窗口，我们自己的窗口盖着的地方涂黑。"""
        try:
            if self._grabber is None:
                self._grabber = self._make_grabber()
            image = self._grabber.grab(game)
            pixels = np.array(image if image.mode == "RGB" else image.convert("RGB"))
        except Exception as exc:  # noqa: BLE001 — 锁屏了、窗口刚关掉：这一眼不看了，下次重新来
            self._close_grabber()
            raise NoPicture(exc) from exc
        self._holes = []
        for r in self._covers():
            x0, y0 = max(0, r.left - game.left), max(0, r.top - game.top)
            x1, y1 = min(game.width, r.left + r.width - game.left), min(game.height, r.top + r.height - game.top)
            if x0 < x1 and y0 < y1:
                pixels[y0:y1, x0:x1] = 0
                self._holes.append((x0, y0, x1, y1))
        return Frame(pixels, t)

    def _aim(self, frame: Frame) -> bool:
        """找到底部那一条在哪、是哪种语言。对准过一次就记住，窗口换了大小再重来。"""
        size = frame.image.shape[1], frame.image.shape[0]
        if size != self._size:
            self._size, self._hud = size, None
            self._frames.clear()
        if self._hud is not None:
            return True
        if find_bar(frame) is not None:
            self._frames.append(frame)
        found = calibrate(self._frames, self._kit.names, self._text) if len(self._frames) >= 2 else None
        if found is None:
            return False
        self._hud, names, _ = found
        self._frames.clear()
        reader = self._kit.reader(names, self._text, self._hud)
        if self._scanner is None:
            self._scanner = Scanner(reader, self._put, LOOK_S, self._clock)
        else:
            self._scanner.reader = reader           # 换了窗口大小、数据：这一局接着看
        snap = names.snap
        self.journal.about(size=list(size), lang="zh" if snap.lang.startswith("zh") else "en", bar=self._hud.bar_dx,
                           set=snap.tft_set, patch=snap.patch)
        return True

    # ---- 认出来的 ----

    def _put(self, reading: Reading) -> None:
        self._coach.feed(reading)
        self.journal.feed(reading)
        if self._fresh is None:
            self._fresh = reading.t
        if self._due is None:
            self._due = max(reading.t + SETTLE_S, self._looked + EVERY_S)

    def _look(self, t: float) -> None:
        """该重新算了就算一次。"""
        now = self._view.now
        quiet = now is not None and not now.over and self._missing >= QUIET          # 前两名打完，多半没有“第几名”的大字
        soon = self._looked + EVERY_S               # 还没有局面时勤快一点：第一个回合号要看够几秒才算数
        if now is not None:                         # 血量、羁绊栏这些也是，看够了马上算
            soon = min(max(soon, now.soon), self._looked + RELOOK_S)
        if self._due is None and (quiet or self._scanner.showing) and t >= soon:
            self._due = t
        if self._due is None or t < self._due:
            return
        self._due, self._looked = None, t
        self._coach.met = self._met()
        self._view = self._coach.look(t, quiet)
        self.looks += 1
        self._after = self.journal.look(t, self._view, self._coach.planner)
        if self._fresh is not None:
            self.waits.append(self._now() - self._fresh)
            self._fresh = None

    # ---- 收拾 ----

    def _close_grabber(self) -> None:
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:  # noqa: BLE001
                pass
            self._grabber = None

    def _release(self) -> None:
        """游戏关掉了：放掉文字识别和截图用的内存。认出来的留着，掉线重连以后接着看。"""
        if self._text is not None:
            release_engine(self._text.engine)
            self._text = self._hud = None           # 认字的要换一个，HudReader 也跟着换：重新对一次
            if self._scanner is not None:
                self._scanner.reader = None
        self._close_grabber()
        self.journal.save()

    def close(self) -> None:
        self._release()

