"""认出“选一件装备”的面板：成装锻造器、神器锻造器、光明装备、纹章，几种锻造器用的是同一块面板。

它不在画面中间，而是从屏幕底部滑上来、盖住商店：一排两到五张卡，每张卡上只有图标和名字，没有说明；
打架时也能一直开着。选了给装备的海克斯以后，海克斯卡还没退完它就滑上来了，所以和海克斯（augments.py）分开认。

位置是 2026-12-24 从 1920×1080 的录像（英文客户端）上量的，一共看了 34 次。界面跟着画面高度缩放、左右居中，
所以都按画面高度的比例记：横向从画面正中往两边算，纵向从画面顶上往下算。相邻两张卡的距离不管几张都一样，整排居中，
所以名字只会出现在固定的几个地方：奇数张时在正中和两边整数格，偶数张时都错开半格。认出的名字不在这些地方的不算，
商店里的羁绊名、聊天、说明框里的装备名就不会误报。

有的羁绊和一件装备同名（S19 的离子火花），商店的卡上写着羁绊名，正好也在那一条里，录像里误报过。商店相邻两张卡
差 0.187 个画面高度，面板上差 0.223，所以同一个名字在两张商店卡上，至少有一张离卡片该在的位置 0.018 以上
（SLOT_TOLERANCE 比这小）。另外一次选的几件都是同一种、互不相同，凑不出两件的不算（羁绊名也有和消耗品同名的）。

散件也在这种面板里选（四选一），但散件没有评级（见 data/ratings.py），认出来也不给界面。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from statistics import median
from typing import Callable, Iterable, Mapping

import numpy as np
from PIL import Image

from tft_helper.data.models import Item
from tft_helper.data.ratings import RATED_KINDS
from tft_helper.vision.augments import Band
from tft_helper.vision.names import NameTable, normalize_name
from tft_helper.vision.ocr import OcrLine
from tft_helper.vision.screen import Rect, thumbnail

# 名字的中心、相邻两张卡中心的距离
NAME_Y = 0.917
SPACING = 0.223
MAX_ITEMS = 5
MIN_ITEMS = 2
# 截的横带：名字那一行，上下留了余量（窗口化时上下可能差几个像素）
BAND_TOP, BAND_BOTTOM = NAME_Y - 0.025, NAME_Y + 0.025
BAND_HALF_WIDTH = 0.60
# 名字的中心离它该在的地方最多差多少（面板上最多差 0.002，商店里和装备同名的羁绊差 0.015 以上）；一排名字的高度最多差多少
SLOT_TOLERANCE = 0.01
ROW_TOLERANCE = 0.01
# 名字下面、卡片下沿上面空着的那块，标签画在这里：上下沿离名字中心多远、左右各多宽
ROOM_TOP, ROOM_BOTTOM = 0.013, 0.058
ROOM_HALF_WIDTH = 0.092
# 读到的字比名字短很多的不算：商店里的羁绊名和它的纹章只差“纹章”（Emblem）几个字（最长的羁绊名是纹章名的 0.73）
MIN_LENGTH = 0.75

# 横带里的画面变了才认字：缩成多大、分成几段来比，一段里平均每个像素差多少算变了（0~255）
STRIP_THUMB = (96, 6)
STRIP_PARTS = 6
STRIP_CHANGE = 4.0
# 平时要大半的段都变了才认：面板有整个商店那么宽，滑上来时每一段都变；商店里一张卡闪一下、鼠标划过只变一两段。
# 面板开着时，还有大半都变过以后的这几秒（可能还没滑到位），有一段变了就再认：换了一件、收起来了
OPEN_PARTS = 4
SETTLE_S = 1.5
# 画面没变也隔这么久再认一次；两次认字至少隔这么久（滑上来的半秒里画面一直在变）
REFRESH_S = 5.0
MIN_GAP_S = 0.3

_RADIANT = re.compile(r"_?Radiant$")


@dataclass(frozen=True)
class ItemMatch:
    item: Item
    score: float   # 1.0 表示归一化后完全一致
    text: str      # 文字识别读到的原文


class ItemIndex:
    """装备名称 → 装备，中文、英文的名字都认。散件、消耗品也放进来：名字像的几件里才能认对是哪一件。"""

    def __init__(self, items: Iterable[Item], en_names: Mapping[str, str] | None = None) -> None:
        self._items = {i.id: i for i in items}
        en_names = en_names or {}
        names = [(name, item) for item in self._items.values() for name in (item.name, en_names.get(item.id, "")) if name]
        self._length = {(item.id, name.isascii()): len(normalize_name(name)) for name, item in names}
        self._table = NameTable(names)
        self._radiant = {_RADIANT.sub("", i): item for i, item in self._items.items() if item.kind == "radiant"}

    def __len__(self) -> int:
        return len(self._table)

    def match(self, text: str) -> ItemMatch | None:
        found = self._table.match(text)
        if found is None:
            return None
        item, score = found
        key = normalize_name(text)
        length = self._length.get((item.id, key.isascii()), len(key))
        return ItemMatch(item, score, text) if len(key) >= MIN_LENGTH * length else None

    def radiant(self, item: Item) -> Item | None:
        """这件成装的光明版，没有时是 None。"""
        return self._radiant.get(item.id) if item.kind == "craftable" else None


def item_band(game_width: int, game_height: int) -> Band:
    """面板上写名字的那一条在游戏画面里的位置。"""
    half = round(game_height * BAND_HALF_WIDTH)
    center = game_width // 2
    left, right = max(0, center - half), min(game_width, center + half)
    top, bottom = round(game_height * BAND_TOP), round(game_height * BAND_BOTTOM)
    return Band(left, top, right - left, bottom - top)


@dataclass(frozen=True)
class FoundItems:
    """面板上的一排：卡片位置（从正中数第几张，偶数张时带半格：-1.5、-0.5、0.5、1.5）→ 装备。"""

    cards: dict[float, ItemMatch]
    missing: tuple[float, ...]   # 看得出有卡、但没认出来的位置
    row: float                   # 名字中心的高度（横带里的像素）


def detect_items(lines: Iterable[OcrLine], index: ItemIndex, band: Band, game_height: float) -> FoundItems | None:
    """认出的一排装备。同一排认不出两件同一种的，或者这一排的字大多不在卡片该在的地方时返回 None。"""
    lines = list(lines)
    # 每行字在哪张卡上：先按奇数张、偶数张分开，哪种对上的多就是哪种
    named: tuple[dict[float, tuple[ItemMatch, OcrLine]], ...] = ({}, {})
    others: tuple[dict[float, OcrLine], ...] = ({}, {})
    for line in lines:
        offset = (line.cx - band.width / 2) / (SPACING * game_height)
        half_steps = round(offset * 2)
        slot = half_steps / 2
        if abs(slot) > (MAX_ITEMS - 1) / 2 or abs(offset - slot) * SPACING > SLOT_TOLERANCE:
            continue
        odd = half_steps % 2
        match = index.match(line.text)
        if match is None:
            others[odd][slot] = line
        elif slot not in named[odd] or match.score > named[odd][slot][0].score:
            named[odd][slot] = (match, line)
    odd = max((0, 1), key=lambda k: (len(named[k]), sum(m.score for m, _ in named[k].values())))
    if len(named[odd]) < MIN_ITEMS:
        return None
    row = median(line.cy for _, line in named[odd].values())
    tolerance = ROW_TOLERANCE * game_height
    cards = {slot: match for slot, (match, line) in sorted(named[odd].items()) if abs(line.cy - row) <= tolerance}
    if len(cards) < MIN_ITEMS:
        return None
    # 整排居中：最左边有第几张，右边就也有。读到了字、对不上名字的也是一张卡
    seen = {*cards, *(slot for slot, line in others[odd].items() if abs(line.cy - row) <= tolerance)}
    # 面板上这一排只有名字，都在卡片正中；商店五张卡的间距不一样，碰巧有两张对上时别的就对不上
    if sum(abs(line.cy - row) <= tolerance for line in lines) - len(seen) > len(cards):
        return None
    cards = same_kind(cards, index)
    kinds = Counter(item.kind for item in {m.item.id: m.item for m in cards.values()}.values())
    if max(kinds.values()) < MIN_ITEMS:
        return None
    last = max(abs(slot) for slot in seen)
    slots = [-last + i for i in range(round(2 * last) + 1)]
    return FoundItems(cards, tuple(s for s in slots if s not in cards), row)


def same_kind(cards: dict[float, ItemMatch], index: ItemIndex) -> dict[float, ItemMatch]:
    """一次选的几件是同一种。文字识别会漏掉半截名字，但不会凭空读出“光明版”：
    只要有一件是光明版，认成普通成装的就是漏了那几个字，换成它的光明版。"""
    if not any(m.item.kind == "radiant" for m in cards.values()):
        return cards
    return {slot: replace(m, item=index.radiant(m.item) or m.item) for slot, m in cards.items()}


# ---------------------------------------------------------------------------
# 盯着这块面板：画面变了才认字
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SeenItem:
    item: Item
    room: Rect      # 卡片上名字下面空着的地方（屏幕物理像素），标签画在这里
    score: float    # 名称的相似度，1.0 是完全一致
    text: str       # 文字识别读到的原文


@dataclass(frozen=True)
class ItemPick:
    """正在选的几件装备，从左到右。没在选、或者选的是没有评级的（散件）时是空的。"""

    items: tuple[SeenItem, ...] = ()
    missing: tuple[Rect, ...] = ()   # 看得出有卡、但没认出来的，名字下面空着的地方

    def __bool__(self) -> bool:
        return bool(self.items)


NOTHING = ItemPick()


def _room(game: Rect, slot: float, name_y: float) -> Rect:
    h = game.height
    center = game.left + game.width / 2 + slot * SPACING * h
    return Rect(round(center - ROOM_HALF_WIDTH * h), round(game.top + name_y + ROOM_TOP * h),
                round(2 * ROOM_HALF_WIDTH * h), round((ROOM_BOTTOM - ROOM_TOP) * h))


class ItemPanel:
    """每次轮询看一眼名字那一条，和上次认字时比，变了（面板滑上来、换了一批、收起来）才认字。

    选装备的人很多只看两三秒就选了，所以面板一滑上来就认，还没滑到位的下次接着认。"""

    def __init__(self) -> None:
        self.pick = NOTHING
        self.lines: tuple[OcrLine, ...] = ()   # 最近一次读到的文字（坐标相对横带），诊断用
        self.ocr_count = 0                      # 一共识别了几次（测试和诊断用）
        self.changes: tuple[float, ...] = ()    # 这次看到的和上次认字时比，每段差多少，差得多的在前（诊断用）
        self._found: FoundItems | None = None
        self._game: Rect | None = None
        self._thumb: np.ndarray | None = None   # 上次认字时的画面
        self._ocr_at = float("-inf")
        self._replaced_at = float("-inf")       # 上次大半都变了的时间

    def forget(self) -> None:
        self.pick = NOTHING
        self._found = None
        self._thumb = None

    def poll(self, game: Rect, now: float, index: ItemIndex, grab: Callable[[Rect], Image.Image],
             read: Callable[[Image.Image], list[OcrLine]]) -> ItemPick:
        """grab 截屏幕上的一块；read 认字，坐标是截图里的像素。"""
        if game != self._game:   # 换了窗口大小、挪了窗口
            self.forget()
            self._game = game
        band = item_band(game.width, game.height)
        image = grab(Rect(game.left + band.left, game.top + band.top, band.width, band.height))
        thumb = thumbnail(image, (0, 0, image.width, image.height), STRIP_THUMB)
        self.changes = strip_changes(thumb, self._thumb) if self._thumb is not None else (255.0,) * STRIP_PARTS
        if self.changes[OPEN_PARTS - 1] > STRIP_CHANGE:
            self._replaced_at = now
        closely = self._found is not None or now - self._replaced_at < SETTLE_S
        changed = closely and self.changes[0] > STRIP_CHANGE
        if now - self._ocr_at < (MIN_GAP_S if changed else REFRESH_S):
            return self.pick
        self.lines = tuple(read(image))
        self.ocr_count += 1
        self._thumb, self._ocr_at = thumb, now
        found = detect_items(self.lines, index, band, game.height)
        if found is not None:
            self._show(_merge(found, self._found, ROW_TOLERANCE * game.height), game, band)
        elif changed:   # 画面没变、只是这次没认出来：面板还开着，接着显示
            self._show(None, game, band)
        return self.pick

    def _show(self, found: FoundItems | None, game: Rect, band: Band) -> None:
        if found == self._found:
            return
        self._found = found
        rated = {slot: m for slot, m in found.cards.items() if m.item.kind in RATED_KINDS} if found else {}
        if found is None or not rated:
            self.pick = NOTHING
            return
        y = band.top + found.row
        self.pick = ItemPick(
            tuple(SeenItem(m.item, _room(game, slot, y), m.score, m.text) for slot, m in rated.items()),
            tuple(_room(game, slot, y) for slot in found.missing),
        )


def strip_changes(new: np.ndarray, old: np.ndarray) -> tuple[float, ...]:
    """两次看到的横带差多少：从左到右分成几段，每段平均每个像素差多少（0~255），差得多的排在前面。"""
    diff = np.abs(new - old)
    return tuple(sorted((float(part.mean()) for part in np.array_split(diff, STRIP_PARTS, axis=1)), reverse=True))


def _merge(new: FoundItems, old: FoundItems | None, tolerance: float) -> FoundItems:
    """新认出的都已经在显示了（正把一件拖出来时会少一件）：接着显示原来那几件，不然就换成新的。
    面板还在往上滑时就认出来了的，名字的高度要跟着变。"""
    if old is None or any(slot not in old.cards or old.cards[slot].item.id != m.item.id for slot, m in new.cards.items()):
        return new
    return old if abs(new.row - old.row) <= tolerance / 4 else replace(old, row=new.row)
