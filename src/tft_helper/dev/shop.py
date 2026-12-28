"""购买框里哪张牌是合奏棋子、哪张是已经有的（开发者功能）。不依赖 Qt，方便测试；画标记、小窗那一页在 shop_marks.py。

只截游戏画面底部的商店和顶上的回合数。怎么认的（位置和门槛是 2026-12-28 照 1080p 的录像量的，英文、简中客户端都有）：

- 合奏：每局有五六个英雄多一个羁绊“合奏”，整局不变。牌上的羁绊一行一个，贴着画的底边往上排，每行前面有个图标，
  所以数图标就行：比名字说明里的羁绊多一行，多出来的就是合奏。它总在最下面一行，再读一下那行字，免得把别的亮点当成图标。
  哪几个一起有是固定的四十组里抽的（collab_groups.py），所以见过一两个有的、几个没有的，就能推出整组。解锁来的娑娜本来就有合奏。
- 已有：场上或者备战席有这个英雄时，整张牌一明一暗地泛白，约 3.3 秒一次（就是游戏自己那个很淡的闪烁）。
  名字条右边有一小块没有字，底色是固定的几种，亮了多少一量就知道。7 费的名字条是流动的蓝紫色，看不出来，改看画里最暗的地方。
- 阵容规划器里的英雄：左上角有个绿方块，手里没有时也照样泛白，牌上看不出有没有。这种牌只有这一局在商店里买过它，才算已有：
  选秀、战利品给的认不出来，买了又卖掉的也看不出来。只有再买一张就升星（正好两张）时，绿方块会换成两颗银星，那就和别的牌一样，泛白就是有，
  见过这样的也记着。

没有字的地方都只看颜色，很便宜；换了一批牌才认一次字（五个名字几十毫秒）。
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Callable, Collection, Iterator, Sequence

import numpy as np
from PIL import Image

from tft_helper.data.models import Trait
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.collab_groups import GROUPS
from tft_helper.dev.shopbar import (
    CARD_W,
    REF_H,
    REF_W,
    SHOP_COLORS,
    SHOP_NAME,
    SHOP_PATCH,
    SHOP_PITCH,
    SHOP_SLOTS,
    SHOP_X0,
    STAGE,
    STAGE_ONE,
    Box,
    bar_shown,
    find_shift,
    patch_color,
    settle_bar,
    shop_cost,
)
from tft_helper.vision.names import NameIndex, normalize_name
from tft_helper.vision.ocr import OcrEngine, OcrUnavailable, create_engine, release_engine
from tft_helper.vision.screen import BLANK_MAX, CLIENT_TFT, GameWindow, Rect, ScreenGrabber, find_game_window, make_grabber
from tft_helper.vision.watcher import NOTE_BACKGROUND, NOTE_BLANK, NOTE_NO_WINDOW, RELEASE_S

logger = logging.getLogger(__name__)

COLLAB = "DA_Collab"        # 合奏的编号这样开头，后面是赛季
COLLAB_MOST = 6             # 一局最多几个英雄有合奏（不算娑娜）：一般五个，里面有要先解锁的英雄时六个
MIN_HEIGHT = 700            # 游戏画面比这还矮（像素）时，羁绊图标太小，数不准

# ---- 一张牌里的位置：x 从牌的左边算，y 是画面高 1080 时的 ----
STRIP_TOP = 870                          # 从这里往下截到底
CARD_TOP, CARD_BOTTOM = 928, 1074        # 画的上沿、名字条的下沿
ROWS = (1024, 998, 972)                  # 羁绊图标的正中，从最下面一行往上
ICON_X, ICON_Y = (11, 28), (-8, 9)       # 图标中间那一块
ICON_WHITE, ICON_SHARE = 150, 0.12       # 图标是白的：有图标时那一块至少 17% 比 150 亮，没有时是 0
ROW_TEXT = (34, 145)                     # 图标右边的羁绊名字
PLAN_MARK = (9, 930, 35, 955)            # 阵容规划器的绿方块
PLAN_SHARE = 0.15                        # 有绿方块时至少 26% 是绿的，没有时最多 3%
LIT = 18                                 # 名字条最暗的通道比平时亮这么多就是在泛白：平时最多 +13，泛白时至少 +23
LIT_OFF = 14.0                           # 泛白最亮的时候还有一道白光跑过，颜色会偏这么多，离别的费用还远（至少 23）
SEVEN = 7                                # 7 费：名字条是流动的蓝紫色
SEVEN_BLUE, SEVEN_EVEN, SEVEN_DARK = 150, 15, 50     # 蓝至少这么亮，红和绿最多差这么多，最暗的通道至少这么亮
FLOOR = (60, 940, 140, 1034)             # 画的中间：里面最暗的 5% 平时接近黑（最多 10，变灰的最多 32），泛白时至少 28，最亮时 50 上下
FLOOR_LIT = 22                           # 鼠标正好停在看颜色的那一小块上时，也像是亮了，但画里还是暗的（15）
SEVEN_FLOOR_LIT = 38                     # 7 费只能看画

# ---- 时间（秒） ----
POLL_S, HIDDEN_POLL_S, AWAY_POLL_S = 0.2, 0.5, 1.0
PULSE_S = 2.4          # 泛白约 3.3 秒一次，中间最多暗 1.8 秒：这么久没见它亮过，就是没在泛白（卖掉了）
GLINT_S = 0.6          # 只亮了一眼、后面这么久都没再亮的，是别的光扫过
BUY_S = 1.0            # 只看到空了一眼，这么久以内整排就换掉了：买完马上刷新
ASK_AGAIN_S = 1.0      # 没认出来的字隔多久再认一次
HOLD_S = 1.0           # 名字突然认不出来（白光正好跑过、鼠标挡着），先当它没变，等这么久
AIM_S, AIM_AGAIN_S = 0.5, 2.0       # 还没对准、对准过但现在看不见时，隔多久找一次底部那一条
STAGE_SOON_S, STAGE_S = 1.0, 5.0    # 隔多久看一眼回合数：还不确定是第几阶段时、确定以后。像是往回走了，马上再看一眼
STAGE_TRUST_S = 30.0   # 这么久以内看清过回合数、没往回走，就还是同一局
BREAK_S = 20.0         # 商店这么久没出现，回来时先看一眼是不是新的一局

SURE_LOOKS = 5         # 字看不清时，连着看到这么多次多出一行，也算合奏；连着这么多次没有多一行，就是没有合奏
DOUBT_LOOKS = 2        # 记着是合奏，牌上却这么多次都没有多一行：先不标
NEW_SHOP = 3           # 这么多格一起换了字，就是刷新
STAGE_SCORE = 0.3      # 回合数至少要认得这么有把握

NOTE_SHOP = "看得见购买框"
NOTE_HIDDEN = "购买框现在看不见（选秀、三选一、在看别人，或者正拖着棋子）"
NOTE_AIMING = "正在找购买框…"
NOTE_NO_DATA = "数据还没下载好"
NOTE_OLD_CLIENT = "只认云顶之弈自己的客户端，英雄联盟客户端里的不认"
NOTE_SMALL = f"游戏窗口太小，认不出来：放大到至少 {MIN_HEIGHT} 像素高"


# ---- 截下来的画面 --------------------------------------------------------------


class NoPicture(RuntimeError):
    """截图失败，比如锁屏了。"""


class Shot:
    """截下来的一块画面，已经缩放成 1080p 时的大小。left、top 是它在 1080p 画面里从哪开始。"""

    def __init__(self, image: np.ndarray, left: float, top: float, bar_dx: float = 0.0) -> None:
        self.image = image
        self.left = left
        self.top = top
        self.bar_dx = bar_dx        # 底部那一条往右挪了多少

    def crop(self, box: Box) -> np.ndarray:
        """裁出一块，超出去的地方是黑的。"""
        w, h = box.size
        x = round(box.x0 - self.left + (self.bar_dx if box.anchor == "bar" else 0))
        y = round(box.y0 - self.top)
        part = self.image[max(0, y):max(0, y + h), max(0, x):max(0, x + w)]
        if part.shape[:2] == (h, w):
            return part
        out = np.zeros((h, w, 3), np.uint8)
        out[max(0, -y):max(0, -y) + part.shape[0], max(0, -x):max(0, -x) + part.shape[1]] = part
        return out

    def card(self, slot: int) -> np.ndarray:
        """第几张牌，从 STRIP_TOP 到名字条的下沿。"""
        return self.crop(Box(SHOP_X0 + slot * SHOP_PITCH, STRIP_TOP, SHOP_X0 + slot * SHOP_PITCH + CARD_W, CARD_BOTTOM, "bar"))


def take(grab: Callable[[Rect], Image.Image], game: Rect, box: Box) -> Shot:
    """截一块。box 是 16:9 的 1080p 画面里的位置，宽屏的画面跟着正中走。"""
    scale = game.height / REF_H
    width, height = box.size
    left, top = game.width / 2 + (box.x0 - REF_W / 2) * scale, box.y0 * scale
    right, bottom = min(game.width, left + width * scale), min(game.height, top + height * scale)
    x0, y0 = math.floor(left), math.floor(top)
    image = grab(Rect(game.left + x0, game.top + y0, math.ceil(right) - x0, math.ceil(bottom) - y0)).convert("RGB")
    if image.size != (width, height):
        image = image.resize((width, height), Image.BOX if scale > 1 else Image.BICUBIC, box=(left - x0, top - y0, right - x0, bottom - y0))
    return Shot(np.asarray(image), box.x0, box.y0)


def card_rect(game: Rect, slot: int, bar_dx: float) -> Rect:
    """第几张牌在屏幕上的位置：从画的上沿到名字条的下沿。"""
    scale = game.height / REF_H
    left = SHOP_X0 + slot * SHOP_PITCH + bar_dx
    return Rect(game.left + round(game.width / 2 + (left - REF_W / 2) * scale), game.top + round(CARD_TOP * scale),
                round(CARD_W * scale), round((CARD_BOTTOM - CARD_TOP) * scale))


def strip_box(game: Rect) -> Box:
    """底部那一条：整个画面那么宽。"""
    beyond = (game.width * REF_H / game.height - REF_W) / 2      # 画面比 16:9 宽出去的，左右各一半
    return Box(-beyond, STRIP_TOP, REF_W + beyond, REF_H)


# ---- 看一张牌 ------------------------------------------------------------------

ONE_LETTER = 27        # 名字还没有这么宽，就只有一个字（一个字二十像素左右）


def trait_rows(card: np.ndarray) -> int:
    """画的左下角有几行羁绊。"""
    for count, y in enumerate(ROWS):
        icon = card[y - STRIP_TOP + ICON_Y[0]:y - STRIP_TOP + ICON_Y[1], ICON_X[0]:ICON_X[1]]
        if (icon.min(axis=2) > ICON_WHITE).mean() < ICON_SHARE:
            return count
    return len(ROWS)


def card_cost(color: np.ndarray) -> int | None:
    """名字条是这个颜色的牌几费：0 是空格，None 是对不上（正在翻牌）。"""
    cost = shop_cost(color, LIT_OFF)
    if cost is None and color[2] > SEVEN_BLUE and abs(color[0] - color[1]) < SEVEN_EVEN and color.min() > SEVEN_DARK:
        return SEVEN
    return cost


def is_lit(card: np.ndarray, color: np.ndarray, cost: int) -> bool:
    """这张牌现在亮不亮（泛白）。color 是名字条的颜色。"""
    x0, y0, x1, y1 = FLOOR
    floor = float(np.percentile(card[y0 - STRIP_TOP:y1 - STRIP_TOP, x0:x1].min(axis=2), 5))
    if cost not in SHOP_COLORS:
        return floor > SEVEN_FLOOR_LIT
    return floor > FLOOR_LIT and float(color.min()) - min(SHOP_COLORS[cost]) > LIT


def has_plan_mark(card: np.ndarray) -> bool:
    """左上角有没有阵容规划器的绿方块。"""
    x0, y0, x1, y1 = PLAN_MARK
    r, g, b = np.moveaxis(card[y0 - STRIP_TOP:y1 - STRIP_TOP, x0:x1].astype(int), 2, 0)
    return float(((g > r + 30) & (g > b + 10) & (g > 70)).mean()) > PLAN_SHARE


def ink(crop: np.ndarray) -> np.ndarray:
    """哪些像素是（白）字，用来看名字换了没有。泛白时底色和字一起变，按两者的正中间分，泛不泛白分出来都一样。"""
    gray = crop.min(axis=2).astype(int)
    low, high = np.percentile(gray, (20, 99))
    return gray > (low + high) / 2 if high - low >= 60 else np.zeros(gray.shape, bool)


def same_ink(a: np.ndarray, b: np.ndarray) -> bool:
    return int(np.count_nonzero(a ^ b)) <= 0.15 * max(40, int(np.count_nonzero(a | b)))


def name_only(strip: np.ndarray, mark: np.ndarray) -> np.ndarray:
    """名字条拿去认字以前：只有一个字的，后面空着一大截，常常什么都读不出来，裁掉。"""
    columns = np.flatnonzero(mark.sum(axis=0) >= 2)
    if len(columns) == 0 or columns[-1] - columns[0] >= ONE_LETTER:
        return strip
    return strip[:, max(0, columns[0] - 6):columns[-1] + 7]


# ---- 名字和羁绊 ----------------------------------------------------------------


def collab_trait(snap: Snapshot) -> Trait | None:
    """这个赛季的合奏羁绊。"""
    return next((t for t in snap.traits.values() if t.id.startswith(COLLAB)), None)


class ShopIndex:
    """认牌要用的表，从 Snapshot 整理出来。中文、英文客户端的名字都认。"""

    def __init__(self, snap: Snapshot, groups: dict[str, str] = GROUPS) -> None:
        self._snap = snap
        units = snap.champions()
        self.cost = {u.id: u.cost for u in units}
        self._names = NameIndex([(name, u.id) for u in units for name in self._called(u.id)], short=0.5)
        self._by_cost = {cost: frozenset(u.id for u in units if u.cost == cost) for cost in set(self.cost.values())}
        trait = collab_trait(snap)
        self.collab = trait.id if trait else ""                                       # 这个赛季没有合奏时是空的
        self.always = frozenset(u.id for u in units if self.collab in u.traits)       # 本来就有合奏的（娑娜）
        most: dict[str, int] = {}                                                     # 同名的几个（两个阿卡丽）按羁绊最多的算
        for u in units:
            most[u.name] = max(most.get(u.name, 0), len(u.traits))
        self.rows = {u.id: most[u.name] for u in units}                               # 平时牌上有几行羁绊
        called = {normalize_name(self._called(u.id)[1]): u.id for u in units}
        lines = [[called.get(normalize_name(name), "") for name in line.split(",")] for line in groups.get(self.collab, "").split("\n") if line.strip()]
        self.groups = tuple(frozenset(line) for line in lines if all(line))           # 每局从这些组里抽一组
        self._lowest: dict[str, NameIndex] = {}
        self._traits = NameIndex([(name, t) for t in snap.traits for name in self._called(t)])

    def _called(self, ident: str) -> tuple[str, str]:
        return self._snap.name(ident), self._snap.en_names.get(ident, "")

    def unit(self, text: str, cost: int | None) -> str:
        """牌上写的是谁，认不出来是空的。知道几费就只在这一费里找；名字一字不差时信名字（按住牌往外拖时会变暗，颜色看成别的费用）。"""
        found = self._names.match(text)
        if found and (found.score == 1.0 or (not cost and found.score >= 0.85)):
            return found.id
        found = self._names.match(text, self._by_cost.get(cost, ())) if cost else None
        return found.id if found else ""

    def fitting(self, collab: Collection[str], plain: Collection[str] = ()) -> list[frozenset[str]]:
        """这一局可能是哪几组：见过有合奏的都在里面，见过没有的一个都不在。都有对不上的时，挑只差一个的：那一个是图标正好被挡住了。"""
        fits = [(len(g.intersection(plain)), g) for g in self.groups if g.issuperset(collab)]
        least = min((n for n, _ in fits), default=0)
        return [g for n, g in fits if n == least <= 1]

    def says_collab(self, unit: str, text: str) -> bool | None:
        """最下面那行写的是不是合奏：是它本来就有的羁绊、或者清清楚楚是别的羁绊时是 False，看不清是 None。"""
        if unit not in self._lowest:
            traits = (self.collab, *self._snap.units[unit].traits)
            self._lowest[unit] = NameIndex([(name, t) for t in traits for name in self._called(t)], floor=0.5)
        found = self._lowest[unit].match(text) or self._traits.match(text)
        return found.id == self.collab if found else None


# ---- 结果 ----------------------------------------------------------------------


@dataclass(frozen=True)
class ShopCard:
    slot: int
    unit: str
    rect: Rect              # 整张牌在屏幕上的位置（物理像素）
    collab: bool = False
    owned: bool = False


@dataclass(frozen=True)
class ShopView:
    game: Rect | None = None
    cards: tuple[ShopCard, ...] = ()      # 购买框里认出来的牌；看不见购买框时是空的
    collab: tuple[str, ...] = ()          # 这一局到现在见过的合奏棋子，先见到的在前
    deduced: tuple[str, ...] = ()         # 还没见过、推出来的合奏棋子，便宜的在前
    groups: tuple[tuple[str, ...], ...] = ()      # 见过一个以后，还剩哪几组可能；只剩一组就是上面两样加起来
    note: str = ""
    shown: bool = False                   # 看得见购买框
    unknown: int = 0                      # 有几张牌没认出来
    next_poll: float = field(default=AWAY_POLL_S, compare=False)      # 隔几秒再看下一眼

    @property
    def marked(self) -> tuple[ShopCard, ...]:
        return tuple(c for c in self.cards if c.collab or c.owned)


# ---- 一直看着 ------------------------------------------------------------------


@dataclass
class _Card:
    """购买框里的一格。时间只算看得见的时候。"""

    ink: np.ndarray
    asked_at: float            # 什么时候认的名字
    unit: str = ""             # 没认出来是空的
    lit: int = 0               # 看到过几次泛白
    dark: float = 0.0          # 多久没见它泛白了
    missed_at: float | None = None       # 名字从什么时候起突然认不出来了
    planned: bool = False      # 见过绿方块
    more: int = 0              # 连着几次看到多一行、又看不清写的什么
    look_again: float = 0.0    # 看过不是合奏的，过了这个时间再看
    plain: int = 0             # 连着几次看到没有多一行


@dataclass
class _Game:
    """这一局记住的事。"""

    collab: dict[str, bool] = field(default_factory=dict)     # 合奏棋子 → 字看清楚了没有（没有就是数图标猜的），先见到的在前
    plain: set[str] = field(default_factory=set)              # 见过没有合奏的
    wrong: int = 0                                            # 记着是合奏、牌上却没有的，见过几个
    had: set[str] = field(default_factory=set)                # 手里有过的：看见买走的，或者泛白又没有绿方块的
    stage: int = 0                                            # 第几阶段，还不知道是 0
    stage_at: float = float("-inf")                           # 最后一次看清是什么时候


class ShopWatcher:
    """隔一会儿 poll() 一次，返回 ShopView。截图、认字都在调用它的线程里做。"""

    def __init__(
        self,
        index: Callable[[], ShopIndex | None],
        *,
        find_window: Callable[[], GameWindow | None] = find_game_window,
        make_grabber: Callable[[], ScreenGrabber] = make_grabber,
        make_engine: Callable[[], OcrEngine] = create_engine,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._index = index
        self._find_window = find_window
        self._make_grabber = make_grabber
        self._make_engine = make_engine
        self._clock = clock
        self._grabber: ScreenGrabber | None = None
        self._engine: OcrEngine | None = None
        self._engine_error = ""
        self._gone_at: float | None = None              # 游戏窗口什么时候不见的
        self._size: tuple[int, int] | None = None
        self._bar_dx: float | None = None
        self._shifts: deque[float | None] = deque(maxlen=8)
        self._aimed_at = float("-inf")
        self._seen_at: float | None = None              # 上一次看见购买框的时间，中间看不见过就是 None
        self._shop_at = float("-inf")                   # 最后一次看见购买框的时间
        self._cards: list[_Card | None] = [None] * SHOP_SLOTS
        self._emptied: dict[int, tuple[_Card, float]] = {}      # 刚空出来的格子 → (原来那张牌, 什么时候空的)：再看一眼才算数
        self._stage_at = float("-inf")
        self._stage_read = 0                            # 上一次读到第几阶段：连着两次一样才算
        self._game = _Game()
        self._told = ShopView()                         # 合奏棋子，看不见购买框的时候照着说
        self.reads = 0                                  # 认过几次名字（测试、诊断用，下面这个也是）
        self.bought: list[tuple[float, str]] = []       # 什么时候看出来买走了谁

    # ---- 每次轮询 ----

    def poll(self) -> ShopView:
        now = self._clock()
        window = self._find_window()
        if window is None:
            if self._gone_at is None:
                self._gone_at = now
            elif now - self._gone_at >= RELEASE_S:
                self._release()
                self._new_game()
            return self._away(None, NOTE_NO_WINDOW, AWAY_POLL_S)
        self._gone_at = None
        game = window.rect
        if window.client != CLIENT_TFT:
            return self._away(game, NOTE_OLD_CLIENT)
        if not window.foreground:
            return self._away(game, NOTE_BACKGROUND)
        if game.height < MIN_HEIGHT:
            return self._away(game, NOTE_SMALL)
        index = self._index()
        if index is None:
            return self._away(game, NOTE_NO_DATA)
        engine = self._ensure_engine()
        if engine is None:
            return self._away(game, f"文字识别不可用：{self._engine_error}")
        try:
            shot = take(self._grab, game, strip_box(game))
            if not self._aim(shot, game, now):
                blank = int(shot.image.max()) <= BLANK_MAX
                return self._away(game, NOTE_BLANK if blank else NOTE_HIDDEN if self._bar_dx is not None else NOTE_AIMING)
            self._check_stage(game, now, engine)
        except NoPicture as exc:
            return self._away(game, f"截图失败：{exc}")
        if not self._look(shot, now, index, engine):
            return self._away(game, NOTE_HIDDEN, POLL_S)             # 一会儿就好：翻完牌、放开手
        self._seen_at = self._shop_at = now
        seen = tuple(self._game.collab)
        groups = tuple(tuple(sorted(g, key=lambda u: (index.cost[u], u))) for g in self._groups(index))
        deduced = tuple(u for u in groups[0] if u not in seen) if len(groups) == 1 else ()
        self._told = replace(ShopView(), collab=seen, deduced=deduced, groups=groups)
        unknown = sum(card is not None and not card.unit for card in self._cards)
        cards = tuple(self._shown(game, shot, index.always.union(seen, deduced)))
        return replace(self._told, game=game, cards=cards, note=NOTE_SHOP, shown=True, unknown=unknown, next_poll=POLL_S)

    def _away(self, game: Rect | None, note: str, next_poll: float = HIDDEN_POLL_S) -> ShopView:
        self._seen_at = None
        return replace(self._told, game=game, note=note, next_poll=next_poll)

    def _shown(self, game: Rect, shot: Shot, collab: Collection[str]) -> Iterator[ShopCard]:
        for slot, card in enumerate(self._cards):
            if card is not None and card.unit:
                yield ShopCard(slot, card.unit, card_rect(game, slot, shot.bar_dx),
                               collab=card.unit in collab and card.plain < DOUBT_LOOKS, owned=self._owned(card))

    # ---- 底部那一条在哪 ----

    def _aim(self, shot: Shot, game: Rect, now: float) -> bool:
        """对准底部那一条，返回看不看得见。对准过一次就记住，窗口换了大小再重来。"""
        if self._size != (game.width, game.height):
            self._size, self._bar_dx = (game.width, game.height), None
            self._shifts.clear()
        if self._bar_dx is not None:
            shot.bar_dx = self._bar_dx
            if bar_shown(shot.crop):
                self._shifts.clear()
                return True
        if now - self._aimed_at < (AIM_S if self._bar_dx is None else AIM_AGAIN_S):
            return False
        self._aimed_at = now
        name = shot.image[round(SHOP_NAME.y0 + 3 - shot.top):round(SHOP_NAME.y1 - 3 - shot.top)]
        self._shifts.append(find_shift(np.median(name, axis=0), SHOP_X0 - shot.left))
        found = settle_bar(self._shifts)
        if found is None:
            return False
        shot.bar_dx = found
        if not bar_shown(shot.crop):
            return False
        self._bar_dx = found
        self._shifts.clear()
        return True

    # ---- 购买框 ----

    def _look(self, shot: Shot, now: float, index: ShopIndex, engine: OcrEngine) -> bool:
        """看一眼五张牌，记在 self._cards 里。被别的东西盖住时返回 False，什么都不改。"""
        colors = [patch_color(shot.crop(SHOP_PATCH.moved(slot * SHOP_PITCH))) for slot in range(SHOP_SLOTS)]
        costs = [card_cost(color) for color in colors]
        if sum(c is None for c in costs) >= 3:
            return False                                             # 正在翻牌
        cards = [shot.card(k) for k in range(SHOP_SLOTS)]
        rows = [trait_rows(card) if cost != 0 else 0 for card, cost in zip(cards, costs)]
        if any(c != 0 for c in costs) and not any(rows):
            return False                                             # 拖着棋子时，整条商店盖上了“出售”
        passed = min(now - self._seen_at, HIDDEN_POLL_S) if self._seen_at is not None else 0.0
        self._update(shot, now, costs, index, engine)
        for slot, card in enumerate(self._cards):
            if card is None or not card.unit:
                continue
            card.planned = card.planned or has_plan_mark(cards[slot])
            cost = index.cost[card.unit]
            if costs[slot] == cost:                                   # 颜色不对是有东西挡着（鼠标、提示框），亮不亮说不准
                self._watch_light(card, is_lit(cards[slot], colors[slot], cost), passed)
            self._watch_traits(card, slot, rows[slot], shot, now, index, engine)
        return True

    def _update(self, shot: Shot, now: float, costs: Sequence[int | None], index: ShopIndex, engine: OcrEngine) -> None:
        """哪几格换了牌、哪几格空了；换了的认名字。"""
        for slot, (card, _) in list(self._emptied.items()):
            if costs[slot] != 0 and self._cards[slot] is None:
                self._cards[slot] = card                              # 又有牌了：没换的话是刚才被挡了一下，换了的话下面会认出来
        ask: dict[int, np.ndarray] = {}
        for slot, cost in enumerate(costs):
            if cost == 0:
                continue
            old, mark = self._cards[slot], ink(shot.crop(SHOP_NAME.moved(slot * SHOP_PITCH)))
            if old is None or not same_ink(old.ink, mark) or (not old.unit and now - old.asked_at >= ASK_AGAIN_S):
                ask[slot] = mark
            else:
                old.missed_at = None
        units = self._read_names(shot, ask, costs, index, engine)
        known = {slot: unit for slot, unit in units.items() if self._cards[slot] is not None and self._cards[slot].unit}
        new_shop = len(known) >= NEW_SHOP or any(unit and unit != self._cards[slot].unit for slot, unit in known.items())
        self._watch_buys(now, costs, new_shop)
        for slot, unit in units.items():
            old = self._cards[slot]
            if old is not None and old.unit == unit != "":
                old.ink, old.missed_at = ask[slot], None              # 还是同一个英雄：接着看，不用从头来
                continue
            if slot in known and not unit and not new_shop:
                old.missed_at = now if old.missed_at is None else old.missed_at
                if now - old.missed_at < HOLD_S:
                    continue
            self._cards[slot] = _Card(ask[slot], now, unit)

    def _read_names(self, shot: Shot, ask: dict[int, np.ndarray], costs: Sequence[int | None], index: ShopIndex,
                    engine: OcrEngine) -> dict[int, str]:
        """这几格写的是谁，认不出来的是空的。"""
        if not ask:
            return {}
        self.reads += 1
        texts = engine.read_rows([name_only(shot.crop(SHOP_NAME.moved(slot * SHOP_PITCH)), mark) for slot, mark in ask.items()])
        return {slot: index.unit(text, costs[slot]) for slot, (text, _) in zip(ask, texts)}

    def _watch_buys(self, now: float, costs: Sequence[int | None], new_shop: bool) -> None:
        """买走：一两格空了，别的牌都没动，再看一眼还是这样；或者空了一眼，整排就换掉了（买完马上刷新）。"""
        for slot, (card, since) in list(self._emptied.items()):
            del self._emptied[slot]
            if card.unit and (now - since <= BUY_S if new_shop else costs[slot] == 0):
                self._game.had.add(card.unit)
                self.bought.append((since, card.unit))
        gone = [slot for slot, cost in enumerate(costs) if cost == 0 and self._cards[slot] is not None]
        for slot in gone:
            if len(gone) <= 2 and not new_shop:
                self._emptied[slot] = (self._cards[slot], now)
            self._cards[slot] = None

    # ---- 已有 ----

    def _watch_light(self, card: _Card, lit: bool, passed: float) -> None:
        """记下泛白的节奏：这一眼亮不亮，离上一眼几秒。"""
        if lit:
            card.lit += 1
            card.dark = 0.0
            if card.lit == SURE_LOOKS and not card.planned:
                self._game.had.add(card.unit)
            return
        card.dark += passed
        if card.dark >= (PULSE_S if card.lit > 1 else GLINT_S):
            if card.lit > 1:
                self._game.had.discard(card.unit)                     # 卖掉了
            card.lit = 0

    def _owned(self, card: _Card) -> bool:
        return card.lit > 0 and (not card.planned or card.unit in self._game.had)

    # ---- 合奏 ----

    def _watch_traits(self, card: _Card, slot: int, rows: int, shot: Shot, now: float, index: ShopIndex, engine: OcrEngine) -> None:
        """数出来的行数和平时比。"""
        usual = index.rows.get(card.unit, 0)
        if not index.collab or card.unit in index.always or not 1 <= usual < len(ROWS):
            return
        if rows != usual + 1:
            card.more = 0
            card.plain = card.plain + 1 if rows == usual else 0
            if card.plain == SURE_LOOKS:
                self._not_collab(card.unit, now)
            return
        card.plain = 0
        if card.unit in self._game.collab or now < card.look_again:
            return
        left = slot * SHOP_PITCH + SHOP_X0
        text, _ = engine.read_rows([shot.crop(Box(left + ROW_TEXT[0], ROWS[0] - 12, left + ROW_TEXT[1], ROWS[0] + 13, "bar"))])[0]
        said = index.says_collab(card.unit, text)
        card.more = card.more + 1 if said is None else 0
        if said or card.more >= SURE_LOOKS:
            self._add_collab(card.unit, bool(said), now, index)
        if said is False or card.more >= SURE_LOOKS:                  # 多出来的那行不是合奏，是画上有个亮点；或者一直看不清
            card.look_again = now + ASK_AGAIN_S

    def _add_collab(self, unit: str, clear: bool, now: float, index: ShopIndex) -> None:
        """又见到一个合奏棋子，clear 是字看清楚了。和前面的凑不成一组，就是换了一局；回合数说还是这一局的话，是前面有猜错的。"""
        known = self._game.collab
        clash = len(known) >= COLLAB_MOST or (index.groups and not index.fitting({unit, *(u for u, sure in known.items() if sure)}))
        if clash and not self._same_game(now):
            self._new_game()
        elif clash and not clear:
            return
        elif clash:
            self._game.collab = {u: sure for u, sure in known.items() if sure}
        self._game.collab[unit] = clear
        self._game.plain.discard(unit)

    def _not_collab(self, unit: str, now: float) -> None:
        """这个英雄这一局没有合奏。一局里不会变：记着有的话，不是记错了，就是换了一局。"""
        self._game.plain.add(unit)
        if self._game.collab.pop(unit, None) is None:
            return
        self._game.wrong += 1
        if self._game.wrong >= 2 and not self._same_game(now):
            self._new_game()

    def _groups(self, index: ShopIndex) -> list[frozenset[str]]:
        """见过一个字看清楚了的合奏棋子以后，还剩哪几组可能。"""
        clear = [u for u, sure in self._game.collab.items() if sure]
        return index.fitting(clear, self._game.plain) if clear else []

    # ---- 换了一局 ----

    def _new_game(self) -> None:
        self._game = _Game()
        self._told = ShopView()
        self._emptied.clear()
        self._stage_read = 0

    def _same_game(self, now: float) -> bool:
        """刚刚还看清过回合数，没往回走。看不清回合数时才靠合奏棋子对不对得上来猜。"""
        return now - self._game.stage_at <= STAGE_TRUST_S

    def _check_stage(self, game: Rect, now: float, engine: OcrEngine) -> None:
        """回合数往回走了，就是新的一局。"""
        if now - self._shop_at >= BREAK_S:
            self._stage_read = 0
        read, known = self._stage_read, self._game.stage
        if now - self._stage_at < (0.0 if 0 < read < known else STAGE_S if read == known > 0 else STAGE_SOON_S):
            return
        self._stage_at = now
        shot = take(self._grab, game, Box(STAGE.x0, STAGE.y0, STAGE_ONE.x1, STAGE.y1))
        stage = read_stage(engine, shot)
        if stage and stage == self._stage_read:
            if stage < self._game.stage:
                self._new_game()
            self._game.stage, self._game.stage_at = stage, now
        self._stage_read = stage or 0

    # ---- 截图和文字识别 ----

    def _grab(self, rect: Rect) -> Image.Image:
        try:
            if self._grabber is None:
                self._grabber = self._make_grabber()
            return self._grabber.grab(rect)
        except Exception as exc:  # noqa: BLE001 — 什么原因都一样：这一眼不看了，下次重新来
            self._close_grabber()
            raise NoPicture(exc) from exc

    def _ensure_engine(self) -> OcrEngine | None:
        if self._engine is None and not self._engine_error:
            try:
                self._engine = self._make_engine()
            except OcrUnavailable as exc:
                self._engine_error = str(exc)
                logger.warning("文字识别不可用：%s", exc)
        return self._engine

    def _close_grabber(self) -> None:
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:  # noqa: BLE001
                pass
            self._grabber = None

    def _release(self) -> None:
        if self._engine is not None:
            release_engine(self._engine)
            self._engine = None
        self._close_grabber()

    def close(self) -> None:
        self._release()


def read_stage(engine: OcrEngine, shot: Shot) -> int | None:
    """现在是第几阶段。第一阶段的“1-3”靠右一些，两个地方都看一眼。"""
    for (text, score), first in zip(engine.read_rows([shot.crop(STAGE), shot.crop(STAGE_ONE)]), (False, True)):
        found = re.fullmatch(r"\D*(\d)\D{0,2}([1-7])\D*", text)
        if found and score >= STAGE_SCORE and found[1] != "0" and (found[1] == "1") == first:
            return int(found[1])
    return None
