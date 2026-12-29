"""购买框里哪张牌是合奏棋子、哪张是已经有的（开发者功能）。不依赖 Qt，方便测试；画标记、小窗那一页在 shop_marks.py。

只截游戏画面底部的商店和顶上的回合数。怎么认的（位置和门槛是 2026-12-28 照 1080p 的录像量的，英文、简中客户端都有）：

- 合奏：每局有五六个英雄多一个羁绊“合奏”，整局不变。牌上的羁绊一行一个，贴着画的底边往上排，每行前面有个图标，
  所以数图标就行：比名字说明里的羁绊多一行，多出来的就是合奏。它总在最下面一行，再读一下那行字，免得把别的亮点当成图标。
  哪几个一起有是固定的四十组里抽的（collab_groups.py），所以见过一两个有的、几个没有的，就能推出整组。解锁来的娑娜本来就有合奏。
- 已有：场上或者备战席有这个英雄时，整张牌一明一暗地泛白，约 3.3 秒一次（就是游戏自己那个很淡的闪烁）。
  名字条右边有一小块没有字，底色是固定的几种，亮了多少一量就知道。7 费的名字条是流动的蓝紫色，看不出来，改看画里最暗的地方。
- 阵容规划器里的英雄：左上角有个绿方块，手里没有时也照样泛白，牌上看不出有没有。这种牌只知道这一局在商店里买没买过，所以标的是“买过”：
  选秀、战利品给的不知道，后来卖没卖掉也看不出来。只有再买一张就升星（正好两张）时，绿方块会换成两颗银星，那就和别的牌一样，泛白就是有，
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
from typing import Callable, Collection, Iterator, Mapping, Sequence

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
from tft_helper.vision.names import NameIndex, NameMatch, normalize_name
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
COVER_GREEN = 18                         # 拖着棋子、道具时商店盖上了一条青色的（“出售”），颜色像 1 费的名字条，但绿比红多 22 左右；1 费的只多 12

# ---- 时间（秒） ----
POLL_S, HIDDEN_POLL_S, AWAY_POLL_S = 0.2, 0.5, 1.0
PULSE_S = 2.4          # 泛白约 3.3 秒一次，中间最多暗 1.8 秒：这么久没见它亮过，就是没在泛白（没有，或者卖掉了）
BUY_S = 1.0            # 只看到空了一眼，这么久以内整排就换掉了：买完马上刷新
ASK_AGAIN_S = 1.0      # 没认出来、没认准的字隔多久再认一次（第一次没认准的，下一眼就再认）
HOLD_S = 1.0           # 名字突然认不出来（白光正好跑过、鼠标挡着），先当它没变，等这么久
AIM_S, AIM_AGAIN_S = 0.5, 2.0       # 还没对准、对准过但现在看不见时，隔多久找一次底部那一条
STAGE_SOON_S, STAGE_S = 1.0, 5.0    # 隔多久看一眼回合数：还不确定是第几阶段时、确定以后。像是往回走了，马上再看一眼
STAGE_TRUST_S = 30.0   # 这么久以内看清过回合数、没往回走，就还是同一局
BREAK_S = 20.0         # 商店这么久没出现，回来时重新看是不是新的一局

SURE_LOOKS = 5         # 字看不清时，连着看到这么多次多出一行，也算合奏；连着这么多次没有多一行，就是没有合奏
SURE_NAME = 0.85       # 名字认得这么准，才拿来推这一局是哪一组：画面糊了一眼，会认成同一费里差不多的
HAS, HAS_NOT = 2, -1   # 一张牌有、没有合奏，各算几分：有是读过字的；没有只是数图标，鼠标正好停在图标上会数错
ODD = 2                # 回合数看不清时，有这么多张牌和前面的对不上，就是换了一局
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


def covered(colors: Sequence[np.ndarray], costs: Sequence[int | None]) -> bool:
    """整条商店是不是盖上了“出售”。鼠标可能正好挡住一格的颜色。"""
    return sum(cost == 1 and color[1] - color[0] > COVER_GREEN for color, cost in zip(colors, costs)) >= SHOP_SLOTS - 1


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

    def unit(self, text: str, cost: int | None) -> NameMatch | None:
        """牌上写的是谁。知道几费就只在这一费里找；名字一字不差时信名字（按住牌往外拖时会变暗，颜色看成别的费用）。"""
        found = self._names.match(text)
        if found and (found.score == 1.0 or (not cost and found.score >= SURE_NAME)):
            return found
        return self._names.match(text, self._by_cost.get(cost, ())) if cost else None

    def likely(self, points: Mapping[str, int]) -> list[frozenset[str]]:
        """这一局最可能是哪几组，一个有的都还没见过时不猜。points 是每个英雄见过几张有合奏的、几张没有的，合起来的分（HAS、HAS_NOT）：
        一组的分是里面几个加起来，取最高的，所以没有的看错一张不要紧。
        见过有合奏的、组里却没有它：组里已经见过三个以上时，是那一张看错了；不然多半是改版以后表过时了，也不猜。"""
        scores = [sum(points.get(u, 0) for u in g) for g in self.groups]
        best, seen = max(scores, default=0), {u: n for u, n in points.items() if n > 0}
        return [g for g, score in zip(self.groups, scores)
                if score == best > 0 and len(g.intersection(seen)) > sum(n for u, n in seen.items() if u not in g)]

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
    planned: bool = False   # 在阵容规划器里：owned 只是说买过，也许已经卖掉了


@dataclass(frozen=True)
class ShopView:
    game: Rect | None = None
    cards: tuple[ShopCard, ...] = ()      # 购买框里认出来的牌；看不见购买框时是空的
    collab: tuple[str, ...] = ()          # 这一局到现在见过的合奏棋子，先见到的在前
    deduced: tuple[str, ...] = ()         # 还没见过、推出来的合奏棋子，便宜的在前
    groups: tuple[tuple[str, ...], ...] = ()      # 见过一个以后，最可能的是哪几组；只剩一组就是上面两样加起来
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
    sure: bool = False         # 名字认准了
    asks: int = 1              # 认过几次了
    lit: int = 0               # 看到过几次泛白
    dark: float = 0.0          # 多久没见它泛白了
    missed_at: float | None = None       # 名字从什么时候起突然认不出来了
    planned: bool = False      # 见过绿方块
    collab: bool = False       # 牌上清清楚楚写着合奏
    more: int = 0              # 连着几次看到多一行、又看不清写的什么
    look_again: float = 0.0    # 看过不是合奏的，过了这个时间再看
    plain: int = 0             # 连着几次看到没有多一行
    points: int = 0            # 这张牌已经给它的英雄记了几分（HAS、HAS_NOT）


@dataclass
class _Gone:
    """空出来的一格：原来是哪张牌，什么时候空的。"""

    card: _Card
    since: float
    had: bool | None = None    # 算作买走的时候，是不是本来就有它；还没算作买走是 None


@dataclass
class _Game:
    """这一局记住的事。"""

    points: dict[str, int] = field(default_factory=dict)      # 每个英雄有没有合奏，见过的牌加起来的分（见 ShopIndex.likely），先见到的在前
    guesses: set[str] = field(default_factory=set)            # 多出一行、但字一直看不清的
    odd: int = 0                                              # 回合数看不清以后，有几张牌和前面的对不上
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
        self._gone: dict[int, _Gone] = {}               # 空出来的格子，刷新以前都记着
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
        self._told = told = self._settle(index)
        unknown = sum(card is not None and not card.unit for card in self._cards)
        cards = tuple(self._shown(game, shot, index.always.union(told.collab, told.deduced)))
        return replace(told, game=game, cards=cards, note=NOTE_SHOP, shown=True, unknown=unknown, next_poll=POLL_S)

    def _away(self, game: Rect | None, note: str, next_poll: float = HIDDEN_POLL_S) -> ShopView:
        self._seen_at = None
        return replace(self._told, game=game, note=note, next_poll=next_poll)

    def _shown(self, game: Rect, shot: Shot, collab: Collection[str]) -> Iterator[ShopCard]:
        for slot, card in enumerate(self._cards):
            if card is not None and card.unit:
                yield ShopCard(slot, card.unit, card_rect(game, slot, shot.bar_dx),
                               collab=card.collab or (card.unit in collab and not card.plain), owned=self._owned(card), planned=card.planned)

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
        cards = [shot.card(k) for k in range(SHOP_SLOTS)]
        rows = [trait_rows(card) if cost != 0 else 0 for card, cost in zip(cards, costs)]
        if sum(c is None for c in costs) >= 3 or covered(colors, costs) or (any(c != 0 for c in costs) and not any(rows)):
            return False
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
        ask: dict[int, np.ndarray] = {}
        for slot, cost in enumerate(costs):
            if cost == 0:
                continue
            mark, gone = ink(shot.crop(SHOP_NAME.moved(slot * SHOP_PITCH))), self._gone.get(slot)
            if self._cards[slot] is None and gone is not None and same_ink(gone.card.ink, mark):
                self._cards[slot] = gone.card
            old = self._cards[slot]
            wait = ASK_AGAIN_S if old is not None and old.asks > 1 else 0.0
            if old is None or not same_ink(old.ink, mark) or (not old.sure and now - old.asked_at >= wait):
                ask[slot] = mark
            else:
                old.missed_at = None
        names = self._read_names(shot, ask, costs, index, engine)
        was = {slot: self._was(slot) for slot in ask}
        changed = [slot for slot, card in was.items() if card is not None and card.unit and not same_ink(card.ink, ask[slot])]
        new_shop = len(changed) >= NEW_SHOP or any(was[k].sure and names[k][1] and names[k][0] != was[k].unit for k in changed)
        self._watch_buys(now, costs, new_shop)
        for slot, (unit, sure) in names.items():
            card = self._cards[slot]
            same = next((c for c in (card, was[slot]) if c is not None and c.unit == unit), None)
            if same is not None:                                      # 还是同一个英雄（或者还是认不出来）：接着看，不用从头来
                same.ink, same.asked_at, same.asks, same.sure, same.missed_at = ask[slot], now, same.asks + 1, same.sure or sure, None
                self._cards[slot] = same
                continue
            if card is not None and card.unit and not sure and not new_shop:
                card.missed_at = now if card.missed_at is None else card.missed_at
                if now - card.missed_at < HOLD_S:
                    continue
            self._cards[slot] = _Card(ask[slot], now, unit, sure)
        for slot, gone in list(self._gone.items()):
            if self._cards[slot] is gone.card:                        # 没有刷新，那张牌又回来了：拖出来又放回去了，或者刚才被挡了一下
                self._put_back(self._gone.pop(slot))

    def _was(self, slot: int) -> _Card | None:
        """这一格原来是哪张牌：空了的算空以前的。"""
        card, gone = self._cards[slot], self._gone.get(slot)
        return gone.card if gone is not None and (card is None or not card.unit) else card

    def _read_names(self, shot: Shot, ask: dict[int, np.ndarray], costs: Sequence[int | None], index: ShopIndex,
                    engine: OcrEngine) -> dict[int, tuple[str, bool]]:
        """这几格写的是谁（认不出来的是空的）、认没认准。"""
        if not ask:
            return {}
        self.reads += 1
        texts = engine.read_rows([name_only(shot.crop(SHOP_NAME.moved(slot * SHOP_PITCH)), mark) for slot, mark in ask.items()])
        found = {slot: index.unit(text, costs[slot]) for slot, (text, _) in zip(ask, texts)}
        return {slot: (name.id, name.score >= SURE_NAME) if name else ("", False) for slot, name in found.items()}

    def _watch_buys(self, now: float, costs: Sequence[int | None], new_shop: bool) -> None:
        """买走：一两格空了，别的牌都没动，再看一眼还是这样；或者空了一眼，整排就换掉了（买完马上刷新）。"""
        for slot, gone in self._gone.items():
            if gone.had is None and (now - gone.since <= BUY_S if new_shop else costs[slot] == 0):
                gone.had = gone.card.unit in self._game.had
                self._game.had.add(gone.card.unit)
                self.bought.append((gone.since, gone.card.unit))
        if new_shop:
            self._gone.clear()
        emptied = [slot for slot, cost in enumerate(costs) if cost == 0 and self._cards[slot] is not None]
        for slot in emptied:
            if len(emptied) <= 2 and not new_shop and self._cards[slot].unit:
                self._gone[slot] = _Gone(self._cards[slot], now)
            self._cards[slot] = None

    def _put_back(self, gone: _Gone) -> None:
        """不是买走。"""
        if gone.had is None:
            return
        self.bought.remove((gone.since, gone.card.unit))
        if not gone.had:
            self._game.had.discard(gone.card.unit)

    # ---- 已有 ----

    def _watch_light(self, card: _Card, lit: bool, passed: float) -> None:
        """记下泛白的节奏：这一眼亮不亮，离上一眼几秒。"""
        if lit:
            card.lit += 1
            card.dark = 0.0
            if card.lit == SURE_LOOKS and not card.planned:
                self._game.had.add(card.unit)
            return
        before, card.dark = card.dark, card.dark + passed
        if before < PULSE_S <= card.dark:
            card.lit = 0
            self._game.had.discard(card.unit)

    def _owned(self, card: _Card) -> bool:
        return card.lit > 0 and (not card.planned or card.unit in self._game.had)

    # ---- 合奏 ----

    def _watch_traits(self, card: _Card, slot: int, rows: int, shot: Shot, now: float, index: ShopIndex, engine: OcrEngine) -> None:
        """数出来的行数和平时比：多一行的，读一下最下面那行写的是不是合奏。清清楚楚写着合奏的，看过一次就够了。"""
        usual = index.rows.get(card.unit, 0)
        if not index.collab or card.unit in index.always or not 1 <= usual < len(ROWS):
            return
        if not card.collab:
            card.plain = card.plain + 1 if rows == usual else 0
            if rows != usual + 1:
                card.more = 0
            elif now >= card.look_again:
                self._read_row(card, slot, shot, now, index, engine)
        if card.collab or card.plain >= SURE_LOOKS:
            self._count(card, HAS if card.collab else HAS_NOT, now, index)

    def _read_row(self, card: _Card, slot: int, shot: Shot, now: float, index: ShopIndex, engine: OcrEngine) -> None:
        """多出一行的牌，最下面那行写的是什么。"""
        left = slot * SHOP_PITCH + SHOP_X0
        text, _ = engine.read_rows([shot.crop(Box(left + ROW_TEXT[0], ROWS[0] - 12, left + ROW_TEXT[1], ROWS[0] + 13, "bar"))])[0]
        said = index.says_collab(card.unit, text)
        card.collab = said is True
        card.more = card.more + 1 if said is None else 0
        if card.more >= SURE_LOOKS and card.sure and self._game.points.setdefault(card.unit, 0) == 0:
            self._game.guesses.add(card.unit)
        if said is False or card.more >= SURE_LOOKS:                  # 多出来的那行不是合奏，是画上有个亮点；或者一直看不清
            card.look_again = now + ASK_AGAIN_S

    def _count(self, card: _Card, points: int, now: float, index: ShopIndex) -> None:
        """看清楚了一张牌有没有合奏，记到这一局里。名字没认准的不记。回合数看不清时，对不上的多了，就是换了一局。"""
        if points == card.points or not card.sure:
            return
        game, told = self._game, self._settle(index)
        others = game.points.get(card.unit, 0) - card.points          # 别的牌记的
        odd = others * points < 0                                     # 正好相反
        if points > 0 and card.unit not in told.collab:               # 多出来一个
            odd = odd or len(told.collab) >= COLLAB_MOST or (len(told.groups) > 0 and not any(card.unit in g for g in told.groups))
        game.odd = 0 if self._same_game(now) else game.odd + odd
        if game.odd >= ODD:
            self._new_game()
            return
        game.points[card.unit], card.points = others + points, points
        game.guesses.discard(card.unit)

    def _settle(self, index: ShopIndex) -> ShopView:
        """照这一局见过的牌，合奏棋子是哪几个。"""
        points, guesses = self._game.points, self._game.guesses
        groups = [tuple(sorted(g, key=lambda u: (index.cost[u], u))) for g in index.likely(points)]
        seen = [u for u, n in points.items() if (n > 0 or u in guesses) and (not groups or any(u in g for g in groups))]
        if len(seen) > COLLAB_MOST:
            seen = [u for u in seen if u not in guesses]
        deduced = [u for u in groups[0] if u not in seen and points.get(u, 0) == 0] if len(groups) == 1 else []
        return ShopView(collab=tuple(seen), deduced=tuple(deduced), groups=tuple(groups))

    # ---- 换了一局 ----

    def _new_game(self) -> None:
        self._game = _Game()
        self._told = ShopView()
        self._gone.clear()
        self._look_anew()

    def _look_anew(self) -> None:
        """现在摆着的牌也许是新一局的：回合数、有没有合奏都重新看。"""
        self._stage_read = 0
        for card in self._cards:
            if card is not None:
                card.collab, card.more, card.look_again, card.plain, card.points = False, 0, 0.0, 0, 0

    def _same_game(self, now: float) -> bool:
        """刚刚还看清过回合数，没往回走。看不清回合数时才靠合奏棋子对不对得上来猜。"""
        return now - self._game.stage_at <= STAGE_TRUST_S

    def _check_stage(self, game: Rect, now: float, engine: OcrEngine) -> None:
        """回合数往回走了，就是新的一局。"""
        if now - self._shop_at >= BREAK_S:
            self._look_anew()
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
