"""一帧画面 → 读数，一段录像 → 一串读数。

HudReader 只管“把这一帧里的某样东西读出来”，Scanner 管“这一帧该读哪几样”：每一帧都先看便宜的东西
（底部那条在不在、商店五张卡的颜色、字有没有变），变了才做文字识别。

读数是 Reading(时间, 种类, 值)，只在和上一次不一样时才记一条，可以存成文件：以后改了拼回合的办法，不用重新认一遍录像。

种类和值：
- bar       底部那一条在不在（True/False）。不在就是在看别人、三选一、选秀，或者画面切走了
- stage     "4-2"
- level     等级；xp：[现有, 升级要]；gold：金币
- shop      五格，英雄 id；空格是 ""，没认出来是 None
- traits    {"rows": [[羁绊 id, 人数或 None, 是否激活], …], "hidden": 9 行以外还有几个}
- units     [场上人数, 人口]，备战时棋盘上的大字
- health    [自己的血量, 排第几]
- items     {"ids": 装备栏里的装备, "complete": 是不是全认出来了}
- augments  自己已选的海克斯，每个是一组可能的 id（共用图标的分不开）
- choice    {"kind": "augment" / "item", "cards": 从左到右的 id}；离开选择界面时是 None
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Sequence

import numpy as np

from tft_helper.data.snapshot import Snapshot
from tft_helper.vision.augments import AugmentIndex, detect_cards, normalize_name, ocr_scale, title_band, unscale_lines
from tft_helper.vision.ocr import OcrLine
from tft_helper.vod.board import TraitTable
from tft_helper.vod.hud import (
    CHOICE_HEADER,
    GOLD,
    HEALTH,
    HEALTH_PITCH,
    LEVEL,
    PLAYERS,
    SHOP_NAME,
    SHOP_PITCH,
    SHOP_SLOTS,
    STAGE,
    TRAIT_ACTIVE_X,
    TRAIT_COUNT,
    TRAIT_HIDDEN,
    TRAIT_IDLE_X,
    TRAIT_PITCH,
    TRAIT_ROWS,
    TRAIT_Y0,
    TRAITS,
    UNIT_COUNT,
    XP,
    Box,
    Frame,
    Hud,
    find_bar,
    settle_bar,
)
from tft_helper.vod.icons import AugmentIcons, ItemIcons
from tft_helper.vod.text import NameIndex, TextReader, glyphs

MAX_LEVEL, MAX_GOLD, MAX_HEALTH = 11, 400, 150
OWN_HEALTH_HEIGHT = 14        # 自己的血量字比别人的大：1080p 上 16~17 像素，别人的最多 11
INK = 130                     # 三个通道都比这亮的算“字”
CHOICE_WORDS = ("选择一个", "chooseone")
STAGE_ROUNDS = {1: 4}         # 第一阶段 4 回合，后面都是 7 回合


@dataclass(frozen=True)
class Reading:
    t: float
    kind: str
    value: Any


class Names:
    """一种语言的名字表。id 各种语言都一样，所以用英文录像认出来的，也能用中文名显示。"""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.table = TraitTable.from_snapshot(snap)
        units = [u for u in snap.units.values() if u.id in self.table.units]
        self.units = NameIndex([(u.name, u.id) for u in units])
        self.by_cost: dict[int, frozenset[str]] = {
            cost: frozenset(u.id for u in units if u.cost == cost) for cost in {u.cost for u in units}}
        self.traits = NameIndex([(t.name, t.id) for t in snap.traits.values()])
        self.augments = AugmentIndex(snap.augments.values())
        self.items = NameIndex([(i.name, i.id) for i in snap.items.values()], floor=0.75)


@dataclass(frozen=True)
class Choice:
    kind: str                  # augment / item
    cards: tuple[str, ...]     # 从左到右


class HudReader:
    def __init__(self, names: Names, text: TextReader, hud: Hud | None = None,
                 items: ItemIcons | None = None, augments: AugmentIcons | None = None) -> None:
        self.names = names
        self.text = text
        self.hud = hud or Hud()
        self.items = items
        self.augments = augments

    # ---- 文字和数字 ----

    def _text(self, frame: Frame, box: Box) -> str:
        return self.text.texts([self.hud.crop(frame, box)])[0][0]

    def stage(self, frame: Frame) -> str | None:
        found = re.fullmatch(r"\D*(\d)\D{0,2}(\d)\D*", self._text(frame, STAGE))
        if not found:
            return None
        stage, rnd = int(found[1]), int(found[2])
        return f"{stage}-{rnd}" if 1 <= stage <= 9 and 1 <= rnd <= STAGE_ROUNDS.get(stage, 7) else None

    def level(self, frame: Frame) -> int | None:
        found = re.search(r"\d+", self._text(frame, LEVEL))
        return int(found[0]) if found and 1 <= int(found[0]) <= MAX_LEVEL else None

    def xp(self, frame: Frame) -> tuple[int, int] | None:
        found = re.fullmatch(r"\D*(\d{1,2})\s*/\s*(\d{1,3})\D*", self._text(frame, XP))
        return (int(found[1]), int(found[2])) if found and int(found[1]) < int(found[2]) else None

    def gold(self, frame: Frame) -> int | None:
        value = self.text.numbers([self.hud.crop(frame, GOLD)])[0]
        return value if value is not None and value <= MAX_GOLD else None

    def unit_count(self, frame: Frame) -> tuple[int, int] | None:
        found = re.fullmatch(r"\D*(\d{1,2})\s*/\s*(\d{1,2})\D*", self._text(frame, UNIT_COUNT))
        if not found:
            return None
        on, cap = int(found[1]), int(found[2])
        return (on, cap) if 0 <= on <= cap + 1 and 1 <= cap <= MAX_LEVEL + 4 else None

    def health(self, frame: Frame) -> tuple[int, int] | None:
        """自己的血量和现在排第几：玩家列表里字最大的那一行。"""
        rows = [self.hud.crop(frame, HEALTH.moved(dy=k * HEALTH_PITCH)) for k in range(PLAYERS)]
        big = [sum(h >= OWN_HEALTH_HEIGHT for _, _, _, h in glyphs(row)) for row in rows]
        order = sorted((k for k in range(PLAYERS) if big[k]), key=lambda k: -big[k])
        for k in order:
            value = self.text.numbers([rows[k]])[0]
            if value is not None and value <= MAX_HEALTH:
                return value, k + 1
        return None

    # ---- 商店 ----

    def shop_names(self, frame: Frame, costs: Sequence[int | None]) -> list[str | None]:
        """五格各是谁。costs 是 Hud.shop_costs() 看颜色得到的费用：0 是空格，知道几费就只在这一费里找。"""
        ask = [k for k in range(SHOP_SLOTS) if costs[k] != 0]
        texts = self.text.texts([self.hud.crop(frame, SHOP_NAME.moved(k * SHOP_PITCH)) for k in ask])
        out: list[str | None] = [""] * SHOP_SLOTS
        for k, (text, _) in zip(ask, texts):
            cost = costs[k]
            match = self.names.units.match(text, self.names.by_cost.get(cost) if cost else None)
            out[k] = match.id if match and (cost or match.score >= 0.85) else None
        return out

    # ---- 羁绊栏 ----

    def traits(self, frame: Frame) -> dict[str, Any] | None:
        """羁绊栏。一行都没认出来时返回 None。"""
        lines = self.text.lines(self.hud.crop(frame, TRAITS))
        names: dict[int, tuple[str, bool, float]] = {}
        below: dict[int, str] = {}
        middle = (TRAIT_ACTIVE_X + TRAIT_IDLE_X) / 2 - TRAITS.x0
        for line in lines:
            y = line.cy + TRAITS.y0 - TRAIT_Y0
            row = round(y / TRAIT_PITCH)
            if not 0 <= row < TRAIT_ROWS:
                continue
            offset = y - row * TRAIT_PITCH
            match = self.names.traits.match(line.text) if abs(offset) <= 9 else None
            if match and (row not in names or match.score > names[row][2]):
                names[row] = (match.id, line.x > middle, match.score)
            elif 10 <= offset <= 26:
                below[row] = line.text
        if not names:
            return None
        active = [r for r in names if names[r][1]]
        counts = dict(zip(active, self.text.numbers(
            [self.hud.crop(frame, TRAIT_COUNT.moved(dy=r * TRAIT_PITCH)) for r in active])))
        table = self.names.table
        rows = []
        for r in sorted(names):
            trait, is_active, _ = names[r]
            count = counts.get(r) if is_active else _idle_count(below.get(r, ""), table.first.get(trait, 1))
            rows.append([trait, count, is_active])
        hidden = 0
        if len(rows) == TRAIT_ROWS:
            found = re.search(r"(\d{1,2})\s*\+", self._text(frame, TRAIT_HIDDEN))
            hidden = int(found[1]) if found else 0
        # 中间缺了一行（名字没认出来）：这份不完整，留着看趋势，但不拿来反推棋盘
        whole = sorted(names) == list(range(len(names)))
        return {"rows": rows, "hidden": hidden, "whole": whole}

    # ---- 选择界面 ----

    def choosing(self, frame: Frame) -> bool:
        text = normalize_name(self._text(frame, CHOICE_HEADER))
        return any(_alike(text, word) for word in CHOICE_WORDS)

    def choice(self, frame: Frame) -> Choice | None:
        """三选一界面上的几张卡：海克斯，或者几件装备。"""
        h, w = frame.image.shape[:2]
        band = title_band(w, h)
        image = frame.image[band.top:band.top + band.height, band.left:band.left + band.width]
        scale = ocr_scale(h)
        if scale != 1.0:
            import cv2

            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        lines = unscale_lines(self.text.lines(image), scale)
        cards = detect_cards(lines, self.names.augments, h)
        if cards:
            return Choice("augment", tuple(c.match.augment.id for c in cards))
        items = _same_row(((line, self.names.items.match(line.text)) for line in lines), h)
        return Choice("item", tuple(items)) if len(items) >= 2 else None


def _alike(text: str, word: str) -> bool:
    from difflib import SequenceMatcher

    return bool(text) and (word in text or SequenceMatcher(None, text, word).ratio() >= 0.7)


def _idle_count(text: str, first: int) -> int | None:
    """没激活的羁绊第二行是“1/3”：现有人数一定比第一档少。读不清时，只有一种可能就用它。"""
    if first == 2:
        return 1
    found = re.search(r"\d", text)
    value = int(found[0]) if found else 0
    return value if 1 <= value < first else None


def _same_row(found: Iterable[tuple[OcrLine, Any]], height: float) -> list[str]:
    """名字在同一排上的几张卡（从左到右）。"""
    hits = [(line, match) for line, match in found if match is not None]
    best: list[tuple[OcrLine, Any]] = []
    for line, _ in hits:
        row = [(l, m) for l, m in hits if abs(l.cy - line.cy) <= 0.015 * height]
        if len(row) > len(best):
            best = row
    return [m.id for l, m in sorted(best, key=lambda x: x[0].cx)]


# ---- 先对准 ------------------------------------------------------------------


NAME_FRAMES = 8


def calibrate(frames: Iterable[Frame], languages: Sequence[Names], text: TextReader) -> tuple[Hud, Names, float] | None:
    """用几十帧对准底部那一条，并看商店名字用哪种语言认得多。返回 (Hud, 名字表, 认出来的比例)，对不上时 None。"""
    kept: dict[int, list[Frame]] = {}      # 偏移差不多的放一起，每组只留几帧（一帧 1080p 有 6 MB）
    shifts: list[float | None] = []
    for frame in frames:
        dx = find_bar(frame)
        if dx is None:
            continue
        shifts.append(dx)
        group = kept.setdefault(round(dx / 3), [])
        if len(group) < NAME_FRAMES:
            group.append(frame)
    dx = settle_bar(shifts)
    if dx is None:
        return None
    hud = Hud(dx)
    near = round(dx / 3)
    good = [f for k in (near, near - 1, near + 1) for f in kept.get(k, [])][:NAME_FRAMES]
    best: tuple[float, Names] | None = None
    for names in languages:
        reader = HudReader(names, text, hud)
        seen = hit = 0
        for frame in good:
            costs = hud.shop_costs(frame)
            for cost, unit in zip(costs, reader.shop_names(frame, costs)):
                if cost:
                    seen += 1
                    hit += bool(unit)
        share = hit / seen if seen else 0.0
        if best is None or share > best[0]:
            best = (share, names)
    if best is None or best[0] < 0.5:
        return None
    return hud, best[1], best[0]


# ---- 一段录像 ----------------------------------------------------------------

FAST, NORMAL, AWAY = 0.1, 0.2, 0.4        # 隔多少秒看一帧：商店刚变过；平时；底部那条不在时
FAST_FOR = 3.0                            # 商店变过以后快多久
EVERY = {                                 # 每样东西至少隔多少秒再看一次
    "stage": 1.0, "level": 1.0, "units": 1.0, "items": 1.0, "traits": 1.0, "augments": 3.0, "health": 2.0,
    "choice": 0.6, "gold": 0.0,
}
REFRESH = {"gold": 2.0, "traits": 8.0}    # 看起来没变也隔这么久重认一次，免得一次认错一直错下去
CALM_TRAITS = 4                           # 羁绊栏最费时间：连着几次都没变（打架时），就慢慢隔到几秒看一次
UNKNOWN_TICKS = 3                         # 商店里有格子连着几帧都认不出来，就先记成没认出来


def ink(crop: np.ndarray) -> np.ndarray:
    """哪些像素是（白）字。比较两帧的字有没有变时用，背景动来动去不影响。"""
    return crop.min(axis=2) > INK


def differs(a: np.ndarray | None, b: np.ndarray, share: float = 0.08) -> bool:
    if a is None or a.shape != b.shape:
        return True
    return int(np.count_nonzero(a ^ b)) > share * max(40, int(np.count_nonzero(a | b)))


class Scanner:
    """一帧一帧喂进来，读数有变化就交给 emit。feed() 返回隔多少秒再要下一帧。"""

    def __init__(self, reader: HudReader, emit: Callable[[Reading], None]) -> None:
        self.reader = reader
        self.emit = emit
        self._last: dict[str, Any] = {}
        self._due: dict[str, float] = {}
        self._ink: dict[str, np.ndarray] = {}
        self._read_at: dict[str, float] = {}
        self._shop_ink: list[tuple[int | None, np.ndarray] | None] = [None] * SHOP_SLOTS
        self._shop: list[str | None] = [None] * SHOP_SLOTS
        self._unknown = 0
        self._busy_until = -1.0
        self._calm = 0

    def _put(self, t: float, kind: str, value: Any) -> bool:
        if kind in self._last and self._last[kind] == value:
            return False
        self._last[kind] = value
        self.emit(Reading(round(t, 2), kind, value))
        if kind in ("stage", "bar", "shop", "units"):
            self._calm = 0
            self._due["traits"] = min(self._due.get("traits", t), t + EVERY["traits"])
        if kind in ("shop", "gold"):
            self._due["stage"] = t        # 新回合开始时商店和金币一起变：马上看一眼回合数
        return True

    def _is_due(self, kind: str, t: float) -> bool:
        if t < self._due.get(kind, -1.0):
            return False
        self._due[kind] = t + EVERY[kind]
        return True

    def _text_changed(self, kind: str, frame: Frame, box: Box) -> bool:
        now = ink(self.reader.hud.crop(frame, box))
        if not differs(self._ink.get(kind), now) and frame.t < self._read_at.get(kind, -1e9) + REFRESH[kind]:
            return False
        self._ink[kind] = now
        self._read_at[kind] = frame.t
        return True

    def feed(self, frame: Frame) -> float:
        t, reader = frame.t, self.reader
        if self._is_due("stage", t):
            stage = reader.stage(frame)
            if stage:
                self._put(t, "stage", stage)
        visible = reader.hud.bar_visible(frame)
        self._put(t, "bar", visible)
        if not visible:
            self._choice(frame)
            return AWAY
        if self._last.get("choice"):
            self._put(t, "choice", None)
        self._read_shop(frame)
        if self._text_changed("gold", frame, GOLD):
            gold = reader.gold(frame)
            if gold is not None:
                self._put(t, "gold", gold)
        if self._is_due("level", t):
            level, xp = reader.level(frame), reader.xp(frame)
            if level:
                self._put(t, "level", level)
            if xp:
                self._put(t, "xp", list(xp))
        if self._is_due("units", t):
            units = reader.unit_count(frame)
            if units:
                self._put(t, "units", list(units))
        if self._is_due("traits", t) and self._text_changed("traits", frame, TRAITS):
            traits = reader.traits(frame)
            changed = bool(traits) and self._put(t, "traits", traits)
            self._calm = 0 if changed else min(self._calm + 1, CALM_TRAITS)
            self._due["traits"] = t + EVERY["traits"] * max(1, self._calm)
        if reader.items and self._is_due("items", t):
            bench = reader.items.read(reader.hud, frame)
            if bench is not None:
                self._put(t, "items", {"ids": list(bench.items), "complete": bench.complete})
        if reader.augments and self._is_due("augments", t):
            augments = reader.augments.read(reader.hud, frame)
            if augments:
                self._put(t, "augments", [list(ids) for ids in augments])
        if self._is_due("health", t):
            health = reader.health(frame)
            if health:
                self._put(t, "health", list(health))
        return FAST if t < self._busy_until else NORMAL

    def _choice(self, frame: Frame) -> None:
        if not self._is_due("choice", frame.t):
            return
        if not self.reader.choosing(frame):
            if self._last.get("choice"):
                self._put(frame.t, "choice", None)
            return
        choice = self.reader.choice(frame)
        if choice:
            self._put(frame.t, "choice", {"kind": choice.kind, "cards": list(choice.cards)})

    def _read_shop(self, frame: Frame) -> None:
        hud = self.reader.hud
        costs = list(hud.shop_costs(frame))
        if sum(c is None for c in costs) >= 3:
            return    # 拖着英雄时整条商店会盖上“出售”，或者正在翻牌：等下一帧
        ask: list[int | None] = [0] * SHOP_SLOTS
        for k, cost in enumerate(costs):
            if cost == 0:
                self._shop[k], self._shop_ink[k] = "", None
                continue
            now = ink(hud.crop(frame, SHOP_NAME.moved(k * SHOP_PITCH)))
            before = self._shop_ink[k]
            if self._shop[k] and before and before[0] == cost and not differs(before[1], now):
                continue
            ask[k] = cost
            self._shop_ink[k] = (cost, now)
        wanted = [k for k in range(SHOP_SLOTS) if ask[k] != 0]
        if wanted:
            names = self.reader.shop_names(frame, ask)
            for k in wanted:
                self._shop[k] = names[k]
        self._unknown = self._unknown + 1 if None in self._shop else 0
        if self._unknown and self._unknown < UNKNOWN_TICKS:
            return
        if self._last.get("shop") != self._shop:
            self._busy_until = frame.t + FAST_FOR
        self._put(frame.t, "shop", list(self._shop))


def scan(frames: Callable[[], Iterator[Frame]] | Any, reader: HudReader,
         progress: Callable[[float], None] | None = None) -> list[Reading]:
    """把一段录像（video.Video 或者测试里的假录像）从头看到尾。它要有 frames()：每次 send 隔多少秒要下一帧。"""
    out: list[Reading] = []
    scanner = Scanner(reader, out.append)
    source = frames.frames() if hasattr(frames, "frames") else frames()
    try:
        frame = next(source)
        while True:
            wait = scanner.feed(frame)
            if progress:
                progress(frame.t)
            frame = source.send(wait)
    except StopIteration:
        pass
    return out
