"""一帧画面 → 读数，一段录像 → 一串读数。

HudReader 只管“把这一帧里的某样东西读出来”，Scanner 管“这一帧该读哪几样”：每一帧都先看便宜的东西
（底部那条在不在、商店五张卡的颜色、字有没有变），变了才做文字识别。

读数是 Reading(时间, 种类, 值)，只在和上一次不一样时才记一条，可以存成文件：以后改了拼回合的办法，不用重新认一遍录像。

种类和值：
- bar       底部那一条在不在（True/False）。不在就是在看别人、三选一、选秀，或者画面切走了
- stage     "4-2"
- level     等级；xp：[现有, 升级要]；gold：金币
- shop      五格，英雄 id；空格是 ""，没认出来是 None
- traits    {"rows": [[羁绊 id, 人数或 None, 是否激活], …], "hidden": 9 行以外还有几个, "missing": 有几行没认出名字}
- units     [场上人数, 人口]，备战时棋盘上的大字；每回合至少记一次
- team      每回合打完时伤害统计里自己上场的英雄，伤害高的在前，每个是 [id, 几星]；中间没认出来的那行是 ["", null]
- health    [自己的血量, 排第几]；出局时血量是 0 或者负数，还不知道排第几时是 None
- items     装备栏从上到下的装备 id，没认出来的格子是 ""，像但是没把握的前面加一个 "?"
- augments  自己已选的海克斯，每个是一组可能的 id（共用图标的分不开），没认出来的是 []
- choice    {"kind": "augment" / "item", "cards": 从左到右认出来的 id}；离开选择界面时是 None
- foe       点开了别人的棋盘，他的羁绊栏：和 traits 一样，多一个 "who"：这一局里第几个看到的人。每点开一次记一次，变了再记。
            只照头像分是不是同一个人，不认是谁、不认名字；头像只记成 12×12 的明暗，不存成图
- result    {"place": 最后第几}；到了结算页还有 "units"：最后场上的英雄 id（没认出来的是 ""），"stars"、"items"：
            他们各是几星、带着哪些装备（没认出来的不算），和 "more"：还有几个没显示
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import product
from typing import Any, Callable, Generator, Iterable, Iterator, Mapping, Sequence

import numpy as np

from tft_helper.data.snapshot import Snapshot
from tft_helper.vision.augments import AugmentIndex, Band, detect_cards, normalize_name, ocr_scale, title_band, unscale_lines
from tft_helper.vision.items import ItemIndex, detect_items, item_band
from tft_helper.vision.ocr import OcrLine
from tft_helper.vod.align import Ruler
from tft_helper.vod.board import TraitTable
from tft_helper.vod.hud import (
    ARROW,
    CHOICE_HEADER,
    FACE,
    GOLD,
    HEALTH,
    HEALTH_PITCH,
    ITEMS_HEADER,
    LEVEL,
    NAME,
    PLACE,
    PLACE_FIRST,
    PLAYERS,
    RESULT_BACK,
    RESULT_ITEM_DY,
    RESULT_MORE,
    RESULT_PITCH,
    RESULT_ROW,
    RESULT_SLOTS,
    RESULT_STAR_DY,
    RESULT_STAR_PITCH,
    RESULT_TOP,
    RESULT_X0,
    RESULT_Y0,
    SHOP_NAME,
    SHOP_PITCH,
    SHOP_SLOTS,
    STAGE,
    STAGE_ONE,
    STRAIGHT,
    TEAM_FRAME,
    TEAM_STARS,
    TEAM_PITCH,
    TEAM_ROWS,
    TEAM_X,
    TEAM_Y0,
    TRAIT_ACTIVE_X,
    TRAIT_COUNT,
    TRAIT_HIDDEN,
    TRAIT_IDLE_X,
    TRAIT_NEED,
    TRAIT_PITCH,
    TRAIT_ROWS,
    TRAIT_Y0,
    TRAITS,
    TRAITS_ASIDE,
    UNIT_COUNT,
    UNIT_COUNT_WIDE,
    XP,
    Box,
    Frame,
    Hud,
    Place,
    find_bar,
    settle_bar,
)
from tft_helper.vod.icons import AugmentIcons, ItemIcons, UnitIcons
from tft_helper.vod.text import NameIndex, TextReader, glyphs, negative

VERSION = 14                  # 认法变了就加一：以前认过的录像可以用 --again 重认
# 这一版只改了哪些的认法：旧读数只重看用得着的那几段，不用全部重认。
# team 是伤害统计里几星，照存下来的时间重看那几帧；away 是底部那一条看不见时看的那些（AWAY_KINDS），重看那几段；
# result 是结算页上的头像，重看每一局打完以后的那一段
ONLY = {7: ("team",), 8: ("away",), 9: ("away",), 10: ("result",), 11: ("result",), 12: ("result",), 13: ("away",), 14: ("result",)}
AWAY_KINDS = ("choice", "items", "health", "foe", "result")
MAX_LEVEL, MAX_GOLD, MAX_HEALTH = 11, 400, 150
RESULT_XS = tuple(RESULT_X0 + k * RESULT_PITCH for k in range(RESULT_SLOTS))      # 结算页上一行头像的中心
PAGE_STATE = ("_size", "_paged", "_wait", "_try_at")          # HudReader 看过前面的结算页才知道的
MAX_EXTRA_UNITS = 4           # 人口最多比等级多几个（海克斯、金铲铲冠冕给的）
OWN_HEALTH_HEIGHT = 14        # 自己的血量字比别人的大：1080p 上 16~17 像素，别人的最多 11
INK = 130                     # 三个通道都比这亮的算“字”
CHOICE_WORDS = ("选择一个", "chooseone")
STAGE_ROUNDS = {1: 4}         # 第一阶段 4 回合，后面都是 7 回合
STAGE_SCORE = 0.3             # 回合数至少要认得这么有把握：框里其实没有字时也会凑出数字来，只有 0.1 左右
RANKS = "一二三四五六七八"
PAGE_SIZES = (0.6, 1.04, 0.005)       # 结算页可能缩到几倍：从多小到多大、隔多少试一次。隔这么多，前几个头像最多差 3 个像素
PAGE_FIRST, PAGE_REACH = 4, 6         # 一个个试的时候只看前几个头像；找到以后，每个头像在周围这么多个像素里找准确的位置
PAGE_NEAR = 0.02                      # 页面滑进来的时候量的大小会偏一点：有头像认不出来时，在这么大的范围里再试一遍
PAGE_LEAST = 3                        # 至少认出这么多个不同的英雄，才算找对了大小
PAGE_RETRY = 0.5                      # 秒：试遍了也没找到（还在淡入、切到了别的页），过这么久再试，一次比一次久一倍。有人不到两秒就关掉
PAGE_USUAL = (1.0, 0.948, 0.939, 0.855, 0.668)     # 见过的几种大小
OWN_GOLD = 45                         # 结算页上只有自己那一行的底是金色：红和绿都比蓝多这么多以上。量到自己的 57 到 115，别人的最多 39
OWN_FACES, OWN_BLANK = 5, 1           # 那一行至少几格头像、最多几格认不出是谁。量过 120 页真的：119 页都认得出，1 页有一格不认得，见过 6 到 8 格；
                                      # 被弄混的别的画面，要么两格以上认不出，要么一共才 4 格
PAGE_GONE, PAGE_CLOSED = 60.0, 5.0    # 秒：这么久没见过结算页，再见到的就是另一局的了；认出来以后这么久没再见到，就是关掉了
ARROW_LIKE, ARROW_GOLD = 0.85, 30.0   # 点开别人时右边那个三角：形状有多像才算（自己头像的金圈、连胜的火圈不到），三角里平均要有多金
ARROW_DARK = 45.0                     # 三角外面是暗的底，中位的亮度不超过这么多（量到最高 42）；游戏大厅那团火光的外面最低 51
ARROW_ROOM, ARROW_PAD, ARROW_LONG = 26, 2, 18      # 比形状时三角正中上下各看多高；从尖的左边几个像素比到右边几个像素
FACE_SIDE, FACE_SLIP = 12, 2          # 头像缩成这么多格宽，每格、每种颜色只记比平均亮还是暗；同一个人每次看也会差一两个像素，挪着比
SAME_FACE = 0.73                      # 有这么多格一样，就是同一个头像。刚点开时鼠标常常还压在头像上，同一个人也只有八成一样；两个人的头像多半不到七成
SAME_ROW = 20                         # 三角的高度差不到这么多，还是同一行
SAME_PANEL = 0.5                      # 两份羁绊栏里有这么多一样的羁绊，像是同一个人的
NAME_PARTS, NAME_GAP = 10, 14         # 名字只记有多宽、墨在从左到右这么多段里各占几成；字里空着的不超过这么多列，再往左就是底板外面的亮背景了
NAME_WIDE, NAME_INK = 3, 0.15         # 宽差几个像素、各段的差加起来，都不超过这么多就是同一个名字
NAMED_FACE = 0.65                     # 名字一样的，头像有这么像就是同一个人：鼠标压着头像时到不了 SAME_FACE
GOLD_FRAME = 125              # 边框偏红、又有这么亮的一定是金色（三星）
GOLD_STARS = 35               # 头像下沿有这么多黄点的是三星。实测 696 个头像：三星都在 50 个以上，别的都不到 20 个


@dataclass(frozen=True)
class Reading:
    t: float
    kind: str
    value: Any


@dataclass(frozen=True)
class Halfway:
    """认到一半的样子，给 scan() 就从那里接着认。"""

    t: float                   # 从第几秒看起
    readings: list[Reading]
    state: dict[str, Any]      # Scanner.state()


class Names:
    """一种语言的名字表。id 各种语言都一样，所以用英文录像认出来的，也能用中文名显示。"""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.table = TraitTable.from_snapshot(snap)
        units = [u for u in snap.units.values() if u.id in self.table.units]
        self.units = NameIndex([(u.name, u.id) for u in units], short=0.5)
        self.by_cost: dict[int, frozenset[str]] = {
            cost: frozenset(u.id for u in units if u.cost == cost) for cost in {u.cost for u in units}}
        self.traits = NameIndex([(t.name, t.id) for t in snap.traits.values()], short=0.5)
        self.augments = AugmentIndex(snap.augments.values())
        self.items = ItemIndex(snap.items.values())


@dataclass(frozen=True)
class Choice:
    kind: str                  # augment / item
    cards: tuple[str, ...]     # 从左到右


class HudReader:
    def __init__(self, names: Names, text: TextReader, hud: Hud | None = None, items: ItemIcons | None = None,
                 augments: AugmentIcons | None = None, units: UnitIcons | None = None, worn: ItemIcons | None = None,
                 fighters: UnitIcons | None = None) -> None:
        """units、worn 是结算页上的头像和头像下面的装备，fighters 是伤害统计里的头像。"""
        self.names = names
        self.text = text
        self.hud = hud or Hud()
        self.items = items
        self.augments = augments
        self.units = units
        self.worn = worn
        self.fighters = fighters
        self._size = 1.0                                          # 结算页缩到几倍：上一次对得上的
        self._paged, self._wait, self._try_at = -math.inf, 0.0, 0.0      # 上一次见到结算页的时间；没找到大小要等多久、几点再试

    # ---- 文字和数字 ----

    def _text(self, frame: Frame, box: Box) -> str:
        return self.text.texts([self.hud.crop(frame, box)])[0][0]

    def stage(self, frame: Frame) -> str | None:
        found = self._stage(frame, STAGE)
        if found is None:
            found = self._stage(frame, STAGE_ONE)
            if found and not found.startswith("1-"):
                return None
        return found

    def _stage(self, frame: Frame, box: Box) -> str | None:
        text, score = self.text.texts([self.hud.crop(frame, box)])[0]
        found = re.fullmatch(r"\D*(\d)\D{0,2}(\d)\D*", text)
        if not found or score < STAGE_SCORE or re.search(r"\(\d+\)", text):        # “(41)”是切去看网页，标签上写的几条通知
            return None
        stage, rnd = int(found[1]), int(found[2])
        return f"{stage}-{rnd}" if 1 <= stage <= 9 and 1 <= rnd <= STAGE_ROUNDS.get(stage, 7) else None

    def level(self, frame: Frame) -> int | None:
        return level_of(self._text(frame, LEVEL))

    def xp(self, frame: Frame) -> tuple[int, int] | None:
        found = re.fullmatch(r"\D*(\d{1,2})\s*/\s*(\d{1,3})\D*", self._text(frame, XP))
        return (int(found[1]), int(found[2])) if found and int(found[1]) < int(found[2]) else None

    def gold(self, frame: Frame) -> int | None:
        value = self.text.numbers([self.hud.crop(frame, GOLD)])[0]
        return value if value is not None and value <= MAX_GOLD else None

    def unit_count(self, frame: Frame, level: int | None = None) -> tuple[int, int] | None:
        """备战时棋盘上的大字“6/6”：场上人数和人口。level 是现在的等级，人口不会比它小，用来挑掉读错的。"""
        wide, narrow = (text for text, _ in self.text.texts(
            [self.hud.crop(frame, UNIT_COUNT_WIDE), self.hud.crop(frame, UNIT_COUNT)]))
        return _count(wide, level, wide=True) or _count(narrow, level)

    def health(self, frame: Frame) -> tuple[int, int | None] | None:
        """自己的血量和现在排第几：玩家列表里字最大的那一行。

        每回合打完，玩家列表会换成几秒伤害统计：自己的血量挪到最上面，下面是一个个英雄的伤害。这时看不出排第几。"""
        rows = [self.hud.crop(frame, HEALTH.moved(dy=k * HEALTH_PITCH)) for k in range(PLAYERS)]
        big = [sum(h >= OWN_HEALTH_HEIGHT for _, _, _, h in glyphs(row)) for row in rows]
        order = sorted((k for k in range(PLAYERS) if big[k]), key=lambda k: -big[k])
        for k in order:
            value = self.text.numbers([rows[k]])[0]
            if value is not None and value <= MAX_HEALTH:
                # 玩家列表里别人的血量不在框里，偶尔把名字的笔画认成 1；读得出别的数字、认得出英雄头像的就是伤害统计
                damage = k == 0 and (any(n is not None and set(str(n)) != {"1"} for n in self.text.numbers(rows[1:])) or bool(self.team(frame)))
                return -value if negative(rows[k]) else value, None if damage else k + 1
        return None

    def team(self, frame: Frame) -> list[list[Any]]:
        """伤害统计里自己上场的英雄，从上到下，每个是 [id, 几星]。没在显示伤害统计时是空的。"""
        for dx in self.hud.team_dxs(frame) if self.fighters else []:
            rows: list[list[Any]] = []
            for k in range(TEAM_ROWS):
                unit = self.fighters.match(self.hud, frame, TEAM_X + dx, TEAM_Y0 + k * TEAM_PITCH)
                edge, below = (self.hud.crop(frame, box.moved(dx, k * TEAM_PITCH)) for box in (TEAM_FRAME, TEAM_STARS))
                rows.append([unit, frame_stars(edge, below)] if unit else ["", None])
            while rows and not rows[-1][0]:       # 英雄从第一行往下连着排：后面的是真没有
                rows.pop()
            if rows:
                return rows
        return []

    def looking_at(self, frame: Frame) -> float | None:
        """点开了别人的棋盘时，玩家列表里他那一行的正中有多高。没在看别人是 None。"""
        import cv2

        strip = self.hud.crop(frame, ARROW).astype(np.float32)
        gold = np.maximum(strip[..., :2].min(axis=2) - strip[..., 2], 0)           # 金色：红和绿都比蓝亮得多。白的鼠标箭头压着也不碍事
        shape = _arrow()
        like = cv2.matchTemplate(gold, shape, cv2.TM_CCOEFF_NORMED)
        top, left = np.unravel_index(int(like.argmax()), like.shape)
        spot = np.s_[top:top + shape.shape[0], left:left + shape.shape[1]]
        around = strip[spot].max(axis=2)[shape == 0]
        if like[top, left] < ARROW_LIKE or gold[spot][shape > 0].mean() < ARROW_GOLD or np.median(around) > ARROW_DARK:
            return None
        return float(ARROW.y0 + top + len(shape) / 2)

    def face(self, frame: Frame, y: float) -> np.ndarray:
        """正在看的人的头像：缩成 FACE_SIDE 格宽，每格每种颜色比平均亮的是 True。只够分是不是同一个人，看不出画的是什么。

        第一张是正中的，后面几张往上下左右各挪了 FACE_SLIP 个像素。"""
        import cv2

        around = FACE.moved(dy=y)
        area = self.hud.crop(frame, Box(around.x0 - FACE_SLIP, around.y0 - FACE_SLIP, around.x1 + FACE_SLIP, around.y1 + FACE_SLIP, around.anchor))
        (w, h), moves = around.size, sorted(product(range(2 * FACE_SLIP + 1), repeat=2), key=lambda at: at != (FACE_SLIP, FACE_SLIP))
        small = np.stack([cv2.resize(area[top:top + h, left:left + w], (FACE_SIDE, FACE_SIDE), interpolation=cv2.INTER_AREA) for top, left in moves])
        return small > small.mean(axis=(1, 2), keepdims=True)

    def name_shape(self, frame: Frame, y: float) -> list[float] | None:
        """正在看的人的名字：[有多宽, 墨在第一段占几成, 第二段, …]。够分是不是同一个名字，看不出写的是什么。没看到字是 None。"""
        line = ink(self.hud.crop(frame, NAME.moved(dy=y))).sum(axis=0)
        on = np.flatnonzero(line >= 2)
        breaks = np.flatnonzero(np.diff(on) > NAME_GAP)
        on = on[breaks[-1] + 1:] if len(breaks) else on          # 名字靠右写
        if len(on) < 8:
            return None
        parts = np.array([part.sum() for part in np.array_split(line[on[0]:on[-1] + 1], NAME_PARTS)])
        return [int(on[-1] - on[0] + 1), *(parts / parts.sum()).round(4).tolist()]

    def again(self, kind: str, frame: Frame, before: Any) -> Any:
        """照着以前的读数重看一帧（见 ONLY）。取到的帧差了一点，看到的不是同一样东西时是 None。"""
        if kind != "team":
            raise ValueError(kind)
        now = self.team(frame)
        return now if [unit for unit, _ in now] == [unit for unit, _ in before] else None

    # ---- 打完了 ----

    def finish(self, frame: Frame) -> dict[str, Any] | None:
        """刚打完时画面中间的大字：第几名。"""
        low, high = (place_of(text) for text, _ in self.text.texts([self.hud.crop(frame, box) for box in (PLACE, PLACE_FIRST)]))
        place = low or (1 if high == 1 else None)
        return {"place": place} if place else None

    def result(self, frame: Frame) -> dict[str, Any] | None:
        """刚打完时、结算页上写的第几名；结算页上还有最后场上的英雄。"""
        title = next(filter(None, (place_of(line.text) for line in self.text.lines(self.hud.crop(frame, RESULT_TOP)))), None)
        place = title or self._own_row(frame)
        if place is None:
            return self.finish(frame)
        y = RESULT_Y0 + (place - 1) * RESULT_ROW
        page = self._page(frame, y)
        if page is None:
            return {"place": place}
        found = [self.units.match(page, frame, x, y) for x in RESULT_XS]
        more = 0
        if found[-1] is None:       # 最后一格不是头像：可能写着“+3”
            digits = re.search(r"\d+", self.text.texts([page.crop(frame, RESULT_MORE.moved(dy=y - RESULT_Y0))])[0][0])
            more = int(digits[0]) if digits and int(digits[0]) <= MAX_LEVEL else 0
        xs = RESULT_XS[:RESULT_SLOTS - 1 if more else _shown(found)]
        return {
            "place": place, "units": [unit or "" for unit, _ in zip(found, xs)], "stars": [_result_stars(page, frame, x, y) for x in xs],
            "items": [list(self.worn.worn(page, frame, x, y + RESULT_ITEM_DY)) if self.worn else [] for x in xs], "more": more,
        }

    def _own_row(self, frame: Frame) -> int | None:
        """结算页上自己是第几行，也就是第几名：只有自己那一行的底是金色的。左上角的“6TH PLACE”常被主播自己的战绩卡压住，这时靠它。

        还在打的画面缩小了看，也会碰巧有一行是金的、有几格像谁的头像。真的结算页上没有回合号，量准大小以后头像一个挨一个都认得出。"""
        for size in dict.fromkeys((self._size, *PAGE_USUAL)) if self.units else ():
            page = self.hud.zoomed(size)
            backs = [np.median(page.crop(frame, RESULT_BACK.moved(dy=k * RESULT_ROW)), axis=(0, 1)) for k in range(PLAYERS)]
            own = [k for k, (r, g, b) in enumerate(backs) if min(r, g) - b >= OWN_GOLD]
            if len(own) != 1:
                continue
            spots = [(x, RESULT_Y0 + own[0] * RESULT_ROW) for x in RESULT_XS]
            if len({self.units.match(page, frame, *spot) for spot in spots} - {None}) < PAGE_LEAST or self.stage(frame):
                continue
            size = self._closest(frame, _around(size), spots)
            found = [self.units.match(self.hud.zoomed(size), frame, *spot) for spot in spots]
            if _shown(found) >= OWN_FACES and found[:_shown(found)].count(None) <= OWN_BLANK:
                self._size = size
                return own[0] + 1
        return None

    def _page(self, frame: Frame, y: float) -> Hud | None:
        """结算页是按多大画的：上次的大小对得上就用它，不然从小到大试一遍，看哪种大小认得出 y 那一行的头像。没找到是 None。"""
        if self.units is None:
            return None
        spots = [(x, y) for x in RESULT_XS]

        def seen(size: float) -> tuple[int, int]:
            """(认出几个不同的英雄, 几格)"""
            found = [unit for spot in spots if (unit := self.units.match(self.hud.zoomed(size), frame, *spot))]
            return len(set(found)), len(found)

        if frame.t - self._paged > PAGE_GONE:
            self._wait, self._try_at = PAGE_RETRY, frame.t
        self._paged = frame.t
        now = seen(self._size)
        known = now[0] >= PAGE_LEAST
        missed = known and now[1] < sum(self.units.drawn(self.hud.zoomed(self._size), frame, *spot) for spot in spots)
        if (missed or not known) and frame.t >= self._try_at:
            # 认出来几个、还有几格认不出来的，多半是第一眼看的时候页面正滑进来，量偏了一点，越往右偏得越多：只在附近试
            size = self._closest(frame, _around(self._size), spots) if known else self._closest(frame, np.arange(*PAGE_SIZES), spots, PAGE_FIRST)
            found = seen(size)
            if found > now and found[0] >= PAGE_LEAST:
                self._size, known = size, True
            else:
                self._try_at, self._wait = frame.t + self._wait, 2 * self._wait
        elif known:
            # 页面滑进来的时候量的，偏得少时头像照样认得出，下面几行的星星和装备却对不上了：每看一眼都再量准一点
            self._size = self._exact(frame, self._size, spots)
        return self.hud.zoomed(self._size) if known else None

    def _closest(self, frame: Frame, sizes: np.ndarray, spots: Sequence[tuple[float, float]], first: int | None = None) -> float:
        """这些大小里，哪一种看这几处（只看前 first 处）的头像最像，再量准一点。"""
        best = max(sizes.tolist(), key=lambda size: self.units.score(self.hud.zoomed(size), frame, spots[:first]))
        return self._exact(frame, best, spots)

    def _exact(self, frame: Frame, size: float, spots: Sequence[tuple[float, float]]) -> float:
        """大小差不多对了以后，照每个头像还偏多少，算出准确的大小。"""
        across = self.hud.offset(frame, "center")
        off = [(x + across, y, found) for x, y in spots if (found := self.units.find(self.hud.zoomed(size), frame, x, y, PAGE_REACH))]
        far = sum(x * x + y * y for x, y, _ in off)
        return float(size * (1 + sum(x * dx + y * dy for x, y, (dx, dy) in off) / far)) if far else size

    # ---- 商店 ----

    def shop_names(self, frame: Frame, costs: Sequence[int | None]) -> list[str | None]:
        """五格各是谁。costs 是 Hud.shop_costs() 看颜色得到的费用：0 是空格，知道几费就只在这一费里找。"""
        ask = [k for k in range(SHOP_SLOTS) if costs[k] != 0]
        texts = self.text.texts([self.hud.crop(frame, SHOP_NAME.moved(k * SHOP_PITCH)) for k in ask])
        out: list[str | None] = [""] * SHOP_SLOTS
        for k, (text, _) in zip(ask, texts):
            cost = costs[k]
            match = self.names.units.match(text, self.names.by_cost.get(cost) if cost else None)
            exact = self.names.units.match(text)
            if exact and exact.score == 1.0 and (match is None or match.score < 1.0):
                match = exact           # 按住牌往外拖时整张变暗，颜色会看成别的费用：名字一字不差，信名字
            out[k] = match.id if match and (cost or match.score >= 0.85) else None
        return out

    # ---- 羁绊栏 ----

    def traits(self, frame: Frame) -> dict[str, Any] | None:
        """羁绊栏。一行都没认出来时返回 None。"""
        aside = self.hud.traits_dx(frame)
        lines = self.text.lines(self.hud.crop(frame, TRAITS.moved(aside)))
        starts = [line.x + TRAITS.x0 for line in lines if self.names.traits.match(line.text)]
        if not aside and starts and min(starts) > (TRAIT_ACTIVE_X + TRAIT_IDLE_X + TRAITS_ASIDE) / 2:
            aside = TRAITS_ASIDE                 # 名字全都靠右：整栏挪过去了，只是装备栏第二列的边框没看出来
            lines = self.text.lines(self.hud.crop(frame, TRAITS.moved(aside)))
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
            elif 10 <= offset <= 26 and re.search(r"\d", line.text):
                below[row] = line.text
        if not names:
            return None
        shown = max([*names, *below]) + 1        # 名字没认出来、下面那行小字认出来了的，也算有这一行
        active = [r for r in names if names[r][1]]
        counts = dict(zip(active, self.text.numbers(
            [self.hud.crop(frame, TRAIT_COUNT.moved(aside, r * TRAIT_PITCH)) for r in active])))
        first = {r: self.names.table.first.get(names[r][0], 1) for r in names if r not in counts}
        idle = {r: _idle_count(below.get(r, ""), n) for r, n in first.items()}
        lost = [r for r, count in idle.items() if count is None and first[r] > 1]          # 那行小字太小，有时候找不到：照位置裁出来再认一次
        if lost:
            again = self.text.texts([self.hud.crop(frame, TRAIT_NEED.moved(aside, r * TRAIT_PITCH)) for r in lost])
            idle |= {r: _idle_count(text, first[r]) for r, (text, _) in zip(lost, again)}
        rows = [[trait, counts[r] if is_active else idle[r], is_active] for r, (trait, is_active, _) in sorted(names.items())]
        hidden = 0
        if shown == TRAIT_ROWS:
            found = re.search(r"(\d{1,2})\s*\+", self._text(frame, TRAIT_HIDDEN.moved(aside)))
            hidden = int(found[1]) if found else 0
        return {"rows": rows, "hidden": hidden, "missing": shown - len(rows)}

    # ---- 选择界面 ----

    def choosing(self, frame: Frame) -> str:
        """正在选什么：augment 是画面中间的三选一海克斯，item 是从屏幕底部滑上来的几件装备。没在选是空的。"""
        for kind, header in (("augment", CHOICE_HEADER), ("item", ITEMS_HEADER)):
            text = normalize_name(self._text(frame, header))
            if any(_alike(text, word) for word in CHOICE_WORDS):
                return kind
        return ""

    def choice(self, frame: Frame, kind: str) -> Choice | None:
        """摆着哪几张卡。kind 是 choosing() 说的。还在滑上来、一张都没认出来时是 None。"""
        _, _, w, h = self.hud.window(frame)
        if kind == "augment":
            cards = [c.match.augment.id for c in detect_cards(self._lines(frame, title_band(w, h)), self.names.augments, h)]
        else:
            band = item_band(w, h)
            found = detect_items(self._lines(frame, band), self.names.items, band, h)
            cards = [match.item.id for _, match in sorted(found.cards.items())] if found else []
        return Choice(kind, tuple(cards)) if cards else None

    def _lines(self, frame: Frame, band: Band) -> list[OcrLine]:
        """游戏画面里这一条上的字，坐标是这一条里的像素。"""
        left, top, _, h = self.hud.window(frame)
        left, top = max(0, left + band.left), max(0, top + band.top)
        image = frame.image[top:top + band.height, left:left + band.width]
        scale = ocr_scale(h)
        if scale < 1.02:                          # 差这么点不值得放大
            scale = 1.0
        else:
            import cv2

            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        return unscale_lines(self.text.lines(image), scale)


def _count(text: str, level: int | None, wide: bool = False) -> tuple[int, int] | None:
    """“10/10”、“6/6” → (场上人数, 人口)。

    人口是两位数时字更宽，要用宽的框；宽的框在一位数时会带进左边的头盔图标，窄的框在两位数时两头都缺，
    所以各管各的。大字的斜杠常常认成 1：“3/3”读成“313”。"""
    if wide:
        found = re.fullmatch(r"\D*(\d{1,2})\s*/\s*(1\d)\D*", text)
    else:
        found = re.fullmatch(r"\D*(\d)\s*/\s*1?(\d)\D*", text)
        if not found and level is not None:
            found = re.fullmatch(r"\D*\d?(\d)1(\d)\D*", text)
    if not found:
        return None
    on, cap = int(found[1]), int(found[2])
    lowest = level or 1
    return (on, cap) if 1 <= on <= cap + 1 and lowest <= cap <= (level or MAX_LEVEL) + MAX_EXTRA_UNITS else None


def place_of(text: str) -> int | None:
    """“6TH PLACE”、“第六名” → 6。空格常常认不出来，1 会认成 I。"""
    plain = "".join(c for c in text.upper() if c.isalnum())
    found = re.search(r"([1-8IL])(?:ST|ND|RD|TH)PLACE", plain)
    if found:
        return int(found[1]) if found[1].isdigit() else 1
    found = re.search(rf"第([1-8{RANKS}])名", plain)
    if found:
        return int(found[1]) if found[1].isdigit() else RANKS.index(found[1]) + 1
    return None


def level_of(text: str) -> int | None:
    """“6级”“Lvl. 6” → 6。画面糊的时候 Lvl. 会读成 Lv1.，那个 1 不是等级。"""
    found = re.findall(r"\d+", re.sub(r"[vVyY][lL1Ii|!]\W*", " ", text))
    return int(found[-1]) if found and 1 <= int(found[-1]) <= MAX_LEVEL else None


def frame_stars(edge: np.ndarray, below: np.ndarray) -> int:
    """伤害统计里的头像是几星。edge 是边框的上沿：棕色一星，银色两星；below 是下沿，三星压着黄色的星星。

    边框一星中位 (80, 60, 45)，两星 (108, 127, 136)。三星的金框有深有浅，红色从 73 到 171，一半和棕色分不开，所以看星星。"""
    import cv2

    r, _, b = np.median(edge.reshape(-1, 3), axis=0)
    hue, full, light = cv2.split(cv2.cvtColor(below, cv2.COLOR_RGB2HSV))
    yellow = int(((hue >= 19) & (hue <= 33) & (full > 110) & (light > 150)).sum())
    return 3 if yellow >= GOLD_STARS or (b < r and r >= GOLD_FRAME) else 2 if b >= r else 1


@lru_cache(maxsize=1)
def _arrow() -> np.ndarray:
    """朝左的金色三角的左半截长什么样：尖的左边留一点暗底，往右每走一个像素上下各宽一个；尖上偏白，走 10 个像素才全是金色。"""
    along = np.arange(-ARROW_PAD, ARROW_LONG) + 0.5
    inside = along - np.abs(np.arange(-ARROW_ROOM, ARROW_ROOM + 1))[:, None]
    return (np.clip(inside + 0.5, 0, 1) * np.interp(along, (0, 10), (0.3, 1))).astype(np.float32)


def stale(version: int) -> tuple[str, ...] | None:
    """第 version 版的读数，后来哪几种的认法改过。None 是改得多，要全部重认。"""
    later = range(version + 1, VERSION + 1)
    return tuple(dict.fromkeys(kind for v in later for kind in ONLY[v])) if all(v in ONLY for v in later) else None


def _around(size: float) -> np.ndarray:
    """差不多是 size 的几种大小。"""
    return np.arange(size - PAGE_NEAR, size + PAGE_NEAR, PAGE_SIZES[2])


def _shown(found: Sequence[str | None]) -> int:
    """结算页上一行显示了几个头像：从左往右排，到最后一个认得出的为止。"""
    return max((k + 1 for k, unit in enumerate(found) if unit), default=0)


def _result_stars(page: Hud, frame: Frame, x: float, y: float) -> int:
    """结算页上的头像几星：上沿居中画着两颗银的或者三颗金的，一星不画。头像自己的边框也可能是银的、金的，所以还要看空当。"""
    def color(k: float) -> tuple[float, float, float]:
        cx, cy = x + k * RESULT_STAR_PITCH, y + RESULT_STAR_DY
        return tuple(page.crop(frame, Box(cx - 2, cy - 2, cx + 2, cy + 2)).mean(axis=(0, 1)))

    left, right, middle = color(-0.5), color(0.5), color(0)
    if _silver(left) and _silver(right) and not _silver(middle):
        return 2
    if all(_gold(c) for c in (color(-1), middle, color(1))) and not (_gold(left) and _gold(right)):
        return 3
    return 1


def _silver(color: Sequence[float]) -> bool:
    """结算页上两星的颜色，量到的是 (165, 178, 175)。"""
    return min(color) >= 130 and max(color) - min(color) <= 40


def _gold(color: Sequence[float]) -> bool:
    """结算页上三星的颜色，量到的是 (186, 152, 67)。"""
    r, g, b = color
    return r >= 150 and g >= 100 and r - b >= 60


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


# ---- 先对准 ------------------------------------------------------------------


NAME_FRAMES = 8


def calibrate(frames: Iterable[Frame], languages: Sequence[Names], text: TextReader, ruler: Ruler | None = None,
              place: Place = STRAIGHT) -> tuple[Hud, Names, float] | None:
    """用几十帧对准画面，并看商店名字用哪种语言认得多。返回 (Hud, 名字表, 认出来的比例)，对不上时 None。

    ruler 用来量整张画面偏了多少；已经知道怎么摆的，就给 place。"""
    kept: dict[int, list[Frame]] = {}      # 偏移差不多的放一起，每组只留几帧（一帧 1080p 有 6 MB）
    shifts: list[float | None] = []
    for frame in frames:
        dx = find_bar(frame, place)
        if dx is None:
            continue
        shifts.append(dx)
        if ruler:
            ruler.look(frame, dx)
        group = kept.setdefault(round(dx / 3), [])
        if len(group) < NAME_FRAMES:
            group.append(frame)
    dx = settle_bar(shifts)
    if dx is None:
        return None
    near = round(dx / 3)
    good = [f for k in (near, near - 1, near + 1) for f in kept.get(k, [])][:NAME_FRAMES]
    moved = ruler.place() if ruler else place
    if moved != place:
        again = settle_bar(find_bar(frame, moved) for frame in good)
        if again is not None:              # 摆正以后反而找不到商店的话，是量错了
            dx, place = again, moved
    hud = Hud(dx, place)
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
    "stage": 1.0, "level": 1.0, "units": 1.0, "items": 0.5, "traits": 1.0, "augments": 3.0, "health": 2.0,
    "choice": 0.6, "result": 0.8, "gold": 0.0, "team": 0.8,
}
REFRESH = {"gold": 2.0, "traits": 8.0, "foe": 3.0}    # 看起来没变也隔这么久重认一次，免得一次认错一直错下去
CALM_TRAITS = 4                           # 羁绊栏最费时间：连着几次都没变（打架时），就慢慢隔到几秒看一次
UNKNOWN_TICKS = 3                         # 商店里有格子连着几帧都认不出来，就先记成没认出来


def clearness(result: Mapping[str, Any]) -> tuple[int, int, int]:
    """第几名、结算页这一眼看清了多少：几个英雄、几件装备、几颗星。页面淡出的时候头像还认得出，装备和星星已经看不清了。"""
    return sum(map(bool, result.get("units", ()))), sum(map(len, result.get("items", ()))), sum(result.get("stars", ()))


def ink(crop: np.ndarray) -> np.ndarray:
    """哪些像素是（白）字。比较两帧的字有没有变时用，背景动来动去不影响。"""
    return crop.min(axis=2) > INK


def differs(a: np.ndarray | None, b: np.ndarray, share: float = 0.08) -> bool:
    if a is None or a.shape != b.shape:
        return True
    return int(np.count_nonzero(a ^ b)) > share * max(40, int(np.count_nonzero(a | b)))


def same_name(a: Sequence[float] | None, b: Sequence[float] | None) -> bool:
    """两次看到的是不是同一个名字（见 HudReader.name_shape）。鼠标盖住一点就对不上，所以对不上不说明是两个人。"""
    return bool(a and b) and abs(a[0] - b[0]) <= NAME_WIDE and sum(abs(x - y) for x, y in zip(a[1:], b[1:])) <= NAME_INK


class Scanner:
    """一帧一帧喂进来，读数有变化就交给 emit。feed() 返回隔多少秒再要下一帧。"""

    def __init__(self, reader: HudReader, emit: Callable[[Reading], None], budget: float = math.inf, clock: Callable[[], float] = time.perf_counter) -> None:
        """budget：看正在打的对局时，一眼最多花几秒。回合数、商店、金币每一眼都看；别的到时间了就留到下一眼，等得最久的先看。
        电脑忙的时候，看一眼要花平时的好几倍，这样买的牌、刷新的商店才不会漏掉。认录像时不限，每一眼都看全。"""
        self.reader = reader
        self.emit = emit
        self.budget = budget
        self._clock = clock
        self._new_game()

    @property
    def showing(self) -> bool:
        """上一眼看得见自己的购买框（底部那一条）。"""
        return bool(self._last.get("bar"))

    def state(self) -> dict[str, Any]:
        """看过前面的画面才记着的东西。换一个 Scanner 用 recall() 放回去，接着认的就和没停过一样。"""
        return {"scanner": {k: v for k, v in vars(self).items() if k not in ("reader", "emit", "budget", "_clock")},
                "page": {k: getattr(self.reader, k) for k in PAGE_STATE}}

    def recall(self, state: Mapping[str, Any]) -> None:
        vars(self).update(state["scanner"])
        vars(self.reader).update(state["page"])

    def _new_game(self, stage: str | None = None) -> None:
        """上一局的东西都忘掉：一样的值在新的一局里也要重新记。"""
        self._last: dict[str, Any] = {"stage": stage} if stage else {}
        self._over = ""                   # 这一局在哪个回合结束的，还没结束是空
        self._due: dict[str, float] = {}
        self._ink: dict[str, np.ndarray] = {}
        self._read_at: dict[str, float] = {}
        self._shop_ink: list[tuple[int | None, np.ndarray] | None] = [None] * SHOP_SLOTS
        self._shop: list[str | None] = [None] * SHOP_SLOTS
        self._unknown = 0
        self._busy_until = -1.0
        self._calm = 0
        self._row: float | None = None    # 正在看别人的话，他那一行有多高
        self._people: list[dict[str, Any]] = []       # 看过的人：头像和名字的样子、上次是第几回合在哪一行看的、有哪些羁绊
        self._panel: dict[str, Any] | None = None     # 羁绊栏上次写的是什么，不管是谁的

    def _put(self, t: float, kind: str, value: Any) -> bool:
        if kind in self._last and self._last[kind] == value:
            return False
        self._last[kind] = value
        self.emit(Reading(round(t, 2), kind, value))
        if kind == "stage":
            self._last.pop("units", None)         # 每回合的人数都重新记一次：没记到就是这回合没看到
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
        t, reader, began = frame.t, self.reader, self._clock()
        if self._is_due("stage", t):
            stage, before = reader.stage(frame), self._last.get("stage", "")
            if stage:
                self._put(t, "stage", stage)
                if stage < "2" < before and not self._over:
                    self._new_game(stage)             # 没看到上一局的名次，又从第一阶段开始了
        visible = reader.hud.bar_visible(frame)
        if visible and self._last.get("stage", "9-9") < self._over:
            self._new_game(self._last["stage"])       # 出局以后回合变小了，自己的商店也回来了：下一局
        if not self._over:
            self._team(frame)                         # 选装备时底部那一条看不见，伤害统计还在
        if self._over or not visible:                 # 出局以后看的都是别人的棋盘，不用认
            self._put(t, "bar", False)
            return self._away(frame)
        self._put(t, "bar", True)
        self._row = None
        if self._last.get("choice"):
            self._put(t, "choice", None)
        self._read_shop(frame)
        if self._text_changed("gold", frame, GOLD):
            gold = reader.gold(frame)
            if gold is not None:
                self._put(t, "gold", gold)
        rest = {"level": self._level, "units": self._units, "traits": self._traits, "items": self._items, "augments": self._augments, "health": self._health}
        order = list(rest) if self.budget == math.inf else sorted(rest, key=lambda kind: self._due.get(kind, -1.0))
        for kind in order:
            if self._is_due(kind, t):
                rest[kind](frame)
                if self._clock() - began >= self.budget:
                    break
        return FAST if t < self._busy_until else NORMAL

    def _level(self, frame: Frame) -> None:
        level, xp = self.reader.level(frame), self.reader.xp(frame)
        if level:
            self._put(frame.t, "level", level)
        if xp:
            self._put(frame.t, "xp", list(xp))

    def _units(self, frame: Frame) -> None:
        units = self.reader.unit_count(frame, self._last.get("level"))
        if units:
            self._put(frame.t, "units", list(units))

    def _traits(self, frame: Frame) -> None:
        if not self._text_changed("traits", frame, TRAITS.moved(self.reader.hud.traits_dx(frame))):
            return
        traits = self.reader.traits(frame)
        self._panel = traits or self._panel
        changed = bool(traits) and self._put(frame.t, "traits", traits)
        self._calm = 0 if changed else min(self._calm + 1, CALM_TRAITS)
        self._due["traits"] = frame.t + EVERY["traits"] * max(1, self._calm)

    def _augments(self, frame: Frame) -> None:
        augments = self.reader.augments.read(self.reader.hud, frame) if self.reader.augments else ()
        if augments:
            self._put(frame.t, "augments", [list(ids) for ids in augments])

    def _away(self, frame: Frame) -> float:
        """底部那一条看不见：在选东西、看别人的棋盘，或者打完了。"""
        self._result(frame)
        if not self._over:
            self._foe(frame)
            self._choice(frame)
        return AWAY if self._row is None else NORMAL       # 连着点开几个人看时，一家只停半秒多

    def away_again(self, before: Mapping[str, Any]) -> Callable[[Frame], float]:
        """重看底部那一条看不见的一段（见 look_away_again）。before 是这一段开始时每样东西是什么。看过的人接着记。"""
        people = self._people
        self._new_game()
        self._last, self._people, self._panel = dict(before), people, before.get("traits")
        return self._away

    def _foe(self, frame: Frame) -> None:
        """点开了别人的棋盘：左边的羁绊栏是他的。"""
        row = self.reader.looking_at(frame)
        if row is None or self._row is None or abs(row - self._row) > SAME_ROW:
            self._row = row                       # 不看了，或者刚点开、换了一个人：他那一行还在往左挪，羁绊栏也可能还没换，下一眼再认
            self._last.pop("foe", None)
            self._ink.pop("foe", None)
            return
        if not self._text_changed("foe", frame, TRAITS.moved(self.reader.hud.traits_dx(frame))):
            return
        traits = self.reader.traits(frame)
        if not traits:
            return
        if "foe" not in self._last and traits == self._panel:       # 三角换过去了，羁绊栏还是刚才那个人的：等下一眼
            self._ink.pop("foe", None)
            return
        self._panel = traits
        self._put(frame.t, "foe", {"who": self._who(frame, row, traits), **traits})

    def _who(self, frame: Frame, row: float, traits: Mapping[str, Any]) -> int:
        """这一局里第几个看到的人。小小英雄撞了的两个人头像一样：这回合在别的行看到过，羁绊不像、名字也对不上的，不是他。"""
        face, name = self.reader.face(frame, row), self.reader.name_shape(frame, row)
        stage, mine = self._last.get("stage"), {trait for trait, *_ in traits["rows"]}
        who, best = len(self._people), 0.0
        for k, p in enumerate(self._people):
            like = float((p["face"] == face).mean(axis=(1, 2, 3)).max())
            alike = len(mine & set(p["traits"])) / max(1, len(mine | set(p["traits"])))
            named = same_name(p["name"], name)
            could = p["stage"] != stage or abs(p["row"] - row) <= SAME_ROW or alike >= SAME_PANEL
            score = like + alike / 2 + named
            if (like >= SAME_FACE and could or named and like >= NAMED_FACE) and score > best:
                who, best = k, score
        first = self._people[who] if who < len(self._people) else {"face": face[0], "name": name}
        self._people[who:who + 1] = [{"face": first["face"], "name": first["name"] or name, "stage": stage, "row": row, "traits": sorted(mine)}]
        return who

    def _items(self, frame: Frame) -> None:
        if self.reader.items:
            self._put(frame.t, "items", list(self.reader.items.read(self.reader.hud, frame)))

    def _team(self, frame: Frame) -> None:
        if not self._is_due("team", frame.t):
            return
        team = self.reader.team(frame)
        if team:
            self._put(frame.t, "team", team)
        else:
            self._last.pop("team", None)          # 收起来以后再出现的是另一回合的，一样也要重新记

    def _health(self, frame: Frame) -> None:
        found = self.reader.health(frame)
        if found:
            value, rank = found
            before = self._last.get("health") or [None, None]
            self._put(frame.t, "health", [value, rank or before[1]])     # 看不出排第几时，还是刚才那个

    def _result(self, frame: Frame) -> None:
        # 最后一下扣血时，底部那一条已经没了。没有回合数的是回了大厅，那时右边的数字不是血量
        if not self._over and self._is_due("health", frame.t) and self.reader.stage(frame):
            self._health(frame)
        before = self._last.get("result")
        # 画面中间的大字有人马上点掉，最短只亮 0.6 秒：还不知道第几名时每一眼都看。结算页要停好几秒，隔一会儿看一眼就行
        found = self.reader.result(frame) if self._is_due("result", frame.t) else None if before else self.reader.finish(frame)
        if not found:
            return
        if before and clearness(found) < clearness(before):
            return
        self._over = self._over or self._last.get("stage") or "9-9"
        self._put(frame.t, "result", found)

    def _choice(self, frame: Frame) -> None:
        if not self._is_due("choice", frame.t):
            return
        kind = self.reader.choosing(frame)
        if not kind:
            if self._last.get("choice"):
                self._put(frame.t, "choice", None)
            return
        choice = self.reader.choice(frame, kind)
        if choice:
            self._put(frame.t, "choice", {"kind": choice.kind, "cards": list(choice.cards)})
        if kind == "item" and self._is_due("items", frame.t):
            self._items(frame)                # 面板只盖住商店。先记下来，关上以后才看得出多了哪件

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


def _watch(source: Generator[Frame, float, None], look: Callable[[Frame], float | None],
           progress: Callable[[float], None] | None = None, after: Callable[[float], None] | None = None) -> None:
    """从头看到尾：look 看一帧，返回隔多少秒要下一帧，不用再看了是 None。每看完一帧，告诉 after 下一帧从第几秒看起。"""
    try:
        frame = next(source)
        while (wait := look(frame)) is not None:
            if after:
                after(frame.t + wait)
            if progress:
                progress(frame.t)
            frame = source.send(wait)
        source.close()
    except StopIteration:
        pass


def scan(frames: Callable[[], Iterator[Frame]] | Any, reader: HudReader, progress: Callable[[float], None] | None = None,
         begun: Halfway | None = None, keep: Callable[[Halfway], None] | None = None) -> list[Reading]:
    """把一段录像（video.Video 或者测试里的假录像）从头看到尾。它要有 frames()：每次 send 隔多少秒要下一帧。

    每看完一帧把认到哪了告诉 keep。拿它给过的那份当 begun，录像从 begun.t 放起，就接着往下认。"""
    out: list[Reading] = []
    scanner = Scanner(reader, out.append)
    if begun:
        out += begun.readings
        scanner.recall(begun.state)
    _watch(frames.frames() if hasattr(frames, "frames") else frames(), scanner.feed, progress,
           (lambda t: keep(Halfway(t, out, scanner.state()))) if keep else None)
    return out


def hidden(readings: Iterable[Reading], end: float) -> list[tuple[float, float]]:
    """自己还没出局、底部那一条却看不见的那几段：选海克斯、选装备都在这里面。"""
    out: list[tuple[float, float]] = []
    since: float | None = None
    for r in readings:
        if r.kind == "bar" and not r.value:
            since = r.t if since is None else since
        elif since is not None and r.kind in ("bar", "result"):
            out.append((since, r.t))
            since = None
    return out if since is None else [*out, (since, end)]


def look_away_again(readings: Sequence[Reading], reader: HudReader, end: float,
                    frames: Callable[[float, float], Generator[Frame, float, None]]) -> list[Reading]:
    """选了什么、第几名这些的认法改过：只重看底部那一条看不见的那几段，别的读数不动。frames(从, 到) 给出那一段的画面。"""
    gaps = hidden(readings, end)
    out = [r for r in readings if r.kind != "choice" and not (r.kind in AWAY_KINDS and any(t0 <= r.t < t1 for t0, t1 in gaps))]
    seen: list[Reading] = []
    scanner = Scanner(reader, seen.append)
    for t0, t1 in gaps:
        before = {**{r.kind: r.value for r in readings if r.kind in (*AWAY_KINDS, "stage", "traits") and r.t < t0}, "choice": None}
        before.pop("result", None)                # 这一局还没打完：以前有的是上一局的
        seen.clear()
        _watch(frames(t0, t1), scanner.away_again(before))
        found = [r for r in seen if r.t < t1]
        out += found
        now = {**before, **{r.kind: r.value for r in found}}
        if now["choice"]:
            out.append(Reading(t1, "choice", None))
        if t1 >= end:
            continue
        # 读数只记变了的。这一段结束时和原来看到的不一样，原来后面又没再记过，就补一条，不然会一直当成这次最后看到的
        was = {**before, **{r.kind: r.value for r in readings if t0 <= r.t <= t1}}
        soon = {r.kind for r in readings if t1 < r.t <= t1 + EVERY.get(r.kind, 0.0)}
        out += [Reading(t1, kind, was[kind]) for kind in ("health", "items") if kind in was and was[kind] != now.get(kind) and kind not in soon]
    return sorted(out, key=lambda r: r.t)


def finished(readings: Iterable[Reading], end: float) -> list[tuple[float, float]]:
    """每一局打完以后的那一段：从看到第几名，到下一局自己的商店又出来。"""
    out: list[tuple[float, float]] = []
    since = None
    for r in [*readings, Reading(end, "bar", True)]:
        if r.kind == "result" and since is None:
            since = r.t
        elif r.kind == "bar" and r.value and since is not None:
            out.append((since, r.t))
            since = None
    return out


def look_at_results_again(readings: Sequence[Reading], reader: HudReader, end: float,
                          frames: Callable[[float, float], Generator[Frame, float, None]]) -> list[Reading]:
    """结算页上头像的认法改过：每一局打完以后的那一段再看一遍，用这次认出来的，别的读数不动。"""
    spans = finished(readings, end)
    old = lambda r: r.kind == "result" and "units" in r.value and any(t0 <= r.t < t1 for t0, t1 in spans)  # noqa: E731
    out = [replace(r, value={"place": r.value["place"]}) if old(r) else r for r in readings if not old(r) or r.t in {t0 for t0, _ in spans}]
    for t0, t1 in spans:
        seen: list[Reading] = []
        last = math.inf                        # 最后一眼看到认得出头像的结算页是什么时候

        def look(frame: Frame) -> float | None:
            nonlocal last
            found = reader.result(frame)
            if found and "units" in found:
                last = frame.t
                if not seen or clearness(found) > clearness(seen[-1].value):
                    seen.append(Reading(round(frame.t, 2), "result", found))
            return EVERY["result"] if frame.t <= last + PAGE_CLOSED else None

        _watch(frames(t0, t1), look)
        out += seen
    return sorted(out, key=lambda r: r.t)
