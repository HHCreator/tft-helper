"""录像识别的测试用：照着游戏界面的位置画出假画面，拼成一段假录像。

真实的录像画面不能放进仓库，所以画面全是画出来的：位置、颜色、字的大小照 2026-12-23 在一局真实录像上量的来，
字体是 Pillow 自带的，装备、海克斯、英雄的图标是随机图案。
数据用 tests/fixtures/metatft 里的那一小份，名字换成英文（Pillow 自带的字体没有中文）。
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Generator, Sequence

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from pick_fake import panel
from tft_fake import raw_data
from tft_helper.data.models import pretty_id
from tft_helper.data.snapshot import Snapshot, build_snapshot
from tft_helper.vod import hud as H
from tft_helper.vod.board import TraitCount, TraitPanel, TraitTable
from tft_helper.vod.hud import STRAIGHT, Frame, Place

W, HEIGHT = H.REF_W, H.REF_H


# ---- 数据 --------------------------------------------------------------------


def english(snap: Snapshot) -> Snapshot:
    """同一份数据，名字换成编号里的英文。"""

    def plain(ident: str) -> str:
        words = re.sub(r"\d+", "", pretty_id(ident)).replace("UniqueTrait", "Solo").replace("Emblem CHANGEME", "Prodigy Emblem")
        words = words.replace(" Indie", "").strip()
        return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)

    out = dataclasses.replace(snap, lang="en_us")
    for table in ("units", "traits", "items", "augments"):
        setattr(out, table, {k: dataclasses.replace(v, name=plain(k)) for k, v in getattr(snap, table).items()})
    return out


@pytest.fixture(scope="session")
def zh() -> Snapshot:
    return build_snapshot(raw_data(), "zh_cn")


@pytest.fixture(scope="session")
def en(zh) -> Snapshot:
    return english(zh)


@pytest.fixture(scope="session")
def table(zh) -> TraitTable:
    return TraitTable.from_snapshot(zh)


def unit(name: str) -> str:
    return "DA_Seraphine19_Indie" if name == "Seraphine" else f"DA_{name}19"


def units(names: str) -> tuple[str, ...]:
    return tuple(unit(n) for n in names.split())


def item(name: str) -> str:
    return f"DA_Component_{name}" if name in (
        "BFSword", "ChainVest", "FryingPan", "GiantsBelt", "NeedlesslyLargeRod", "NegatronCloak", "RecurveBow",
        "SparringGloves", "Spatula", "TearOfTheGoddess") else f"DA_{name}"


def trait_panel(board: Sequence[str], snap: Snapshot, table: TraitTable, *, emblems: Sequence[str] = (),
                stars: dict[str, int] | None = None, page: int = 1) -> TraitPanel:
    """这套棋盘在游戏里会显示成什么羁绊栏：激活的在前（档位高的先），没激活的按差多少排，一页最多 9 行。"""
    count = Counter(t for u in set(board) for t in table.units[u])
    count.update(emblems)
    rows = []
    for trait, n in count.items():
        if trait in table.starred:
            n = sum((stars or {}).get(u, 1) for u in set(board) if trait in table.units[u])
        points = snap.traits[trait].breakpoints
        active = n >= points[0]
        level = sum(n >= p for p in points)
        order = (0, -level) if active else (1, -n / points[0])
        rows.append((order, snap.name(trait), TraitCount(trait, n, active)))
    rows.sort(key=lambda r: r[:2])
    return TraitPanel(tuple(r[2] for r in rows[(page - 1) * H.TRAIT_ROWS:page * H.TRAIT_ROWS]), max(0, len(rows) - H.TRAIT_ROWS) if page == 1 else 0)


# ---- 图标 --------------------------------------------------------------------


@lru_cache(maxsize=None)
def pattern(ident: str, flat: bool = False) -> np.ndarray:
    """一张随机图案（RGBA）。同一个 id 每次都一样；flat=True 时像海克斯图标，形状只在红色通道里。"""
    rng = np.random.default_rng(int.from_bytes(ident.encode()[-7:], "big"))
    if flat:
        blocks = (rng.random((8, 8)) > 0.55).astype(np.uint8) * 255
        big = np.asarray(Image.fromarray(blocks).resize((64, 64), Image.BICUBIC))
        out = np.zeros((64, 64, 4), np.uint8)
        out[..., 0], out[..., 3] = big, 255
        return out
    blocks = rng.integers(0, 255, (6, 6, 3), dtype=np.uint8)
    out = np.full((64, 64, 4), 255, np.uint8)
    out[..., :3] = np.asarray(Image.fromarray(blocks).resize((64, 64), Image.BICUBIC))
    return out


# ---- 画面 --------------------------------------------------------------------


def ordinal(n: int) -> str:
    return f"{n}{ {1: 'ST', 2: 'ND', 3: 'RD'}.get(n, 'TH') }"


@dataclass(frozen=True)
class Screen:
    """一瞬间的界面。"""

    stage: str = "2-1"
    level: int = 4
    xp: tuple[int, int] = (2, 10)
    gold: int = 10
    shop: tuple[str, ...] = ("",) * 5
    panel: TraitPanel = TraitPanel(())
    count: tuple[int, int] | None = None          # “6/6”，只有备战时才有
    health: tuple[int, int] = (100, 1)
    items: tuple[str, ...] = ()                    # "" 是空格：刚拖走一件，下面的还没补上来
    augments: tuple[str, ...] = ()
    away: str = ""                                 # "" 看自己；other 看别人或者选秀；choice 三选一；out 出局画面；result 结算页；lobby 回到大厅
    who: int = 0                                   # other 时点开的是第几个人（1~7），0 是没点开谁：选秀
    theirs: TraitPanel = TraitPanel(())            # 他的羁绊栏
    order: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7) # 玩家列表里别人从上到下是第几个人
    twins: tuple[int, ...] = ()                    # 这几个人的小小英雄一样
    pointer: bool = False                          # 鼠标还压在点开的那个人的头像上
    cards: tuple[str, ...] = ()                    # 三选一的三张海克斯，或者面板上的几件装备（id）
    damage: tuple[int, ...] = ()                   # 每回合打完那几秒，右边换成伤害统计
    team: tuple[str, ...] = ()                     # 伤害统计里从上到下是哪些英雄
    stars: tuple[int, ...] = ()                    # 伤害统计（和结算页）里他们各几星，没写的是一星
    worn: tuple[tuple[str, ...], ...] = ()         # 结算页上他们各带着什么
    guest: bool = False                            # 在别人的棋盘上打
    dim: bool = False                              # 打开了阵容规划器，画面变暗
    lit: tuple[int, ...] = ()                      # 商店里哪几格带高亮
    place: int = 0                                 # 出局画面和结算页：第几名
    final: tuple[str, ...] = ()                    # 结算页上自己最后的棋盘


PEOPLE = ("", "Acorn lil", "Bumblebee lil", "Cat lil", "Dragonfly lil", "Elm lil", "Fishing Rod lil", "Goose lil")      # 玩家列表里别人的名字
OPENED = 19                                        # 点开了谁，他那一行往左挪这么多个像素


def two(s: Screen) -> bool:
    """装备超过 10 件，装备栏开着两列。"""
    return len(s.items) > H.BENCH_SLOTS


@lru_cache(maxsize=None)
def font(size: int):
    return ImageFont.load_default(size)


def paste(image: Image.Image, icon: Image.Image, x: float, y: float) -> None:
    """把图标的左上角贴在 (x, y)，不用正好是整数像素。"""
    import cv2

    left, top = int(x), int(y)
    move = np.array([[1, 0, x - left], [0, 1, y - top]], np.float64)
    image.paste(Image.fromarray(cv2.warpAffine(np.asarray(icon), move, (icon.width + 1, icon.height + 1))), (left, top))


def put(image: np.ndarray, place: Place) -> np.ndarray:
    """主播把游戏画面缩放、拖动过以后录下来的样子，空出来的地方是黑的。"""
    import cv2

    move = np.array([[place.zoom, 0, place.dx], [0, place.zoom, place.dy]], np.float64)
    return cv2.warpAffine(image, move, (image.shape[1], image.shape[0]), flags=cv2.INTER_LINEAR)


class Painter:
    def __init__(self, snap: Snapshot, bar_dx: int = 0, width: int = W, place: Place = STRAIGHT, stats_dx: int = 0,
                 two_columns: bool = False, page: float = 1.0, page_title: bool = True, card: bool = False, dim: float = 1.0) -> None:
        """stats_dx：伤害统计的面板窄一些，里面的头像往右挪了几个像素；two_columns：它展开成了左右两栏。
        page：结算页朝左上角缩到几倍；page_title：左上角的“6TH PLACE”跟不跟着缩；card：它被主播自己的战绩卡压住了。dim：录像偏暗，颜色都乘这么多。"""
        self.snap = snap
        self.bar_dx = bar_dx
        self.width = width
        self.place = place
        self.stats_dx = stats_dx
        self.two_columns = two_columns
        self.page = page
        self.page_title = page_title
        self.card = card
        self.dim = dim
        self.extra = width - W
        rng = np.random.default_rng(7)
        small = rng.integers(50, 95, (68, 120, 3), dtype=np.uint8)
        self.arena = Image.fromarray(small).resize((width, HEIGHT), Image.BICUBIC)
        self._memo: dict[Screen, np.ndarray] = {}

    def __call__(self, screen: Screen) -> np.ndarray:
        if screen not in self._memo:
            if len(self._memo) > 40:
                self._memo.clear()
            image = self._paint(screen)
            image = image if self.place == STRAIGHT else put(image, self.place)
            self._memo[screen] = image if self.dim == 1 else (image * self.dim).astype(np.uint8)
        return self._memo[screen]

    def _x(self, x: float, anchor: str) -> float:
        extra = {"left": 0, "right": self.extra}.get(anchor, self.extra / 2)
        return x + extra + (self.bar_dx if anchor == "bar" else 0)

    def _text(self, draw: ImageDraw.ImageDraw, x: float, y: float, text: str, size: int, anchor: str = "center",
              at: str = "mm", fill=(240, 240, 240)) -> None:
        draw.text((self._x(x, anchor), y), text, font=font(size), fill=fill, anchor=at)

    def _digits(self, draw, x: float, y: float, value: int, height: int, anchor: str, fill=(240, 240, 240)) -> None:
        """字高正好是 height 像素的数字。"""
        size = next(s for s in range(8, 80) if font(s).getbbox("8")[3] - font(s).getbbox("8")[1] >= height)
        self._text(draw, x, y, str(value), size, anchor, fill=fill)

    def _paint(self, s: Screen) -> np.ndarray:
        image = self.arena.copy()
        d = ImageDraw.Draw(image)
        d.rectangle([self._x(700, "center"), 0, self._x(1220, "center"), 36], fill=(18, 26, 30))
        stage = H.STAGE_ONE if s.stage.startswith("1-") else H.STAGE
        self._text(d, (stage.x0 + stage.x1) / 2, 17, s.stage, 22)
        if s.away == "result":
            return self._result(s)
        if s.away == "lobby":
            return self._lobby(s)
        self._players(d, s)
        self._damage(image, d, s)
        if s.away == "out":
            y = 179 if s.place == 1 else 330          # 得了第一的写得高一截
            self._text(d, 960, y - 42, "YOU FINISHED", 17, fill=(176, 171, 151))
            self._text(d, 960, y, f"{ordinal(s.place)} PLACE", 50, fill=(237, 228, 210))
            return np.asarray(image.convert("L").convert("RGB"))
        self._looking(image, d, s)
        self._traits(d, *((s.theirs, 0) if s.away == "other" else (s.panel, H.TRAITS_ASIDE * two(s))))
        if s.away:
            if s.away == "choice":
                if s.cards and s.cards[0] in self.snap.items:      # 选装备：从屏幕底部滑上来的面板，盖住商店，装备栏还看得见
                    self._bench(image, d, s)
                    return np.asarray(panel([self.snap.name(card) for card in s.cards], size=(self.width, HEIGHT), image=image, fill=(14, 20, 22)))
                self._text(d, 960, 203, "Choose One", 38)
                for k, card in enumerate(s.cards):
                    x = 960 + (k - (len(s.cards) - 1) / 2) * 406
                    d.rectangle([self._x(x - 180, "center"), 300, self._x(x + 180, "center"), 780], fill=(24, 30, 48))
                    self._text(d, x, 572, self.snap.name(card), 26)
            return np.asarray(image)
        self._bench(image, d, s)
        for k, ident in enumerate(s.augments):
            shape = np.asarray(Image.fromarray(pattern(ident, True)[..., 0]).resize((43, 43), Image.LANCZOS))
            tint = (shape[..., None] / 255 * np.array([230, 190, 90])).astype(np.uint8)
            x = H.AUGMENT_CENTER[0] + H.AUGMENT_AWAY * s.guest + (k - (len(s.augments) - 1) / 2) * H.AUGMENT_PITCH
            image.paste(Image.fromarray(tint), (round(self._x(x, "center") - 21.5), round(H.AUGMENT_CENTER[1] - 21.5)))
        if s.count:
            self._count(d, *s.count)
        self._bar(d, s)
        if s.dim:
            return (np.asarray(image) * 0.4 + 11.5).astype(np.uint8)
        return np.asarray(image)

    def _bench(self, image: Image.Image, d: ImageDraw.ImageDraw, s: Screen) -> None:
        """装备栏。超过 10 件时右边再打开一列，格子有亮一点的边框。"""
        for k in range(H.BENCH_SLOTS * (1 + two(s))):
            right, down = divmod(k, H.BENCH_SLOTS)
            x, y = H.BENCH_X + right * H.BENCH_MORE, H.BENCH_Y0 + down * H.BENCH_PITCH
            d.rectangle([x - 22, y - 22, x + 22, y + 22], fill=(16, 20, 26), outline=(92, 98, 88) if right else None)
            if k < len(s.items) and s.items[k]:
                icon = Image.fromarray(pattern(s.items[k])[..., :3]).resize((38, 38), Image.LANCZOS)
                paste(image, icon, x - 19, y - 19)

    def _rows(self, s: Screen) -> list[int]:
        """玩家列表从上到下是第几个人，自己是 0。"""
        rows = list(s.order)
        rows.insert(s.health[1] - 1, 0)
        return rows[:H.PLAYERS]

    def _players(self, d: ImageDraw.ImageDraw, s: Screen) -> None:
        """右边的玩家列表：自己的血量字大；别人的血量在更右边，框里只有名字的几个字母，点开了的那一行整行往左挪一点。或者几秒伤害统计。"""
        middle = (H.HEALTH.x0 + H.HEALTH.x1) / 2
        stats = bool(s.damage or s.team)
        for k, who in enumerate(self._rows(s)):
            y = (H.HEALTH.y0 + H.HEALTH.y1) / 2 + k * H.HEALTH_PITCH
            d.rectangle([self._x(1700, "right"), y - 24, self._x(1920, "right"), y + 24], fill=(20, 28, 32))
            if k == (0 if stats else s.health[1] - 1):
                self._digits(d, middle, y, s.health[0], 16, "right")
            elif stats:
                if k == 1:
                    self._text(d, 1800, y, "Damage Dealt", 13, "right")
            else:
                x = OPENED if s.away == "other" and who and who == s.who else 0
                self._text(d, 1812 - x, y, PEOPLE[who], 13, "right", "rm")
                self._digits(d, 1842 - x, y, 77 - 6 * k, 10, "right")

    def _looking(self, image: Image.Image, d: ImageDraw.ImageDraw, s: Screen) -> None:
        """玩家列表里每个人的头像。点开了谁，他那一行往左挪一点、多一圈亮边，屏幕最右边多一个朝左的三角；购买框换成一个蓝色的大按钮。"""
        if s.damage or s.team:
            return
        for k, who in enumerate(self._rows(s)):
            x, y = self._x(1880, "right"), (H.HEALTH.y0 + H.HEALTH.y1) / 2 + k * H.HEALTH_PITCH
            if s.away == "other" and who and who == s.who:
                x -= OPENED
                d.ellipse([x - 24, y - 24, x + 24, y + 24], fill=(246, 236, 180))
                tip, end = self._x(1898, "right"), self._x(1920, "right")
                d.polygon([(tip, y), (end, y - 22), (end, y + 22)], fill=(185, 157, 93))
                d.polygon([(tip + 9, y), (end, y - 13), (end, y + 13)], fill=(123, 95, 38))
                d.polygon([(tip, y), (tip + 4, y - 4), (tip + 4, y + 4)], fill=(213, 204, 176))
            elif not who:          # 自己的头像大一圈，外面是金圈；连胜时圈外还冒着火：都伸到三角那一条里，也是金色
                d.polygon([(x + r * np.cos(a), y + r * np.sin(a)) for a, r in zip(np.linspace(0, 2 * np.pi, 41), [29, 39] * 21)], fill=(236, 170, 62))
                d.ellipse([x - 31, y - 31, x + 31, y + 31], fill=(20, 28, 32), outline=(226, 182, 78), width=6)
            face = Image.fromarray(pattern(f"tactician{s.twins[0] if who in s.twins else who}")[..., :3]).resize((40, 40), Image.LANCZOS)
            image.paste(face, (round(x - 20), round(y - 20)))
            if s.pointer and s.away == "other" and who and who == s.who:
                hand = [(-5, -9), (-5, 13), (0, 9), (6, 19), (12, 16), (7, 7), (15, 7)]
                d.polygon([(x + dx, y + dy) for dx, dy in hand], fill=(232, 222, 196), outline=(40, 34, 28))
        if s.away == "other":
            d.rounded_rectangle([self._x(831, "center"), 939, self._x(1089, "center"), 1020], 8, fill=(26, 84, 140))

    def _damage(self, image: Image.Image, d: ImageDraw.ImageDraw, s: Screen) -> None:
        """伤害统计：每个英雄一行，头像（边框的颜色说明几星，下沿压着星星）和伤害。"""
        if s.team or s.damage:
            d.rectangle([self._x(1705 + 2 * self.stats_dx, "right"), 326, self._x(1919, "right"), 764], fill=H.TEAM_COLOR)
            if self.two_columns:           # 展开成左右两栏：头像左边隔着一条竖线，还有一条更宽的底色
                d.rectangle([self._x(1690, "right"), 326, self._x(1760, "right"), 764], fill=H.TEAM_COLOR)
                x = H.TEAM_EDGE + self.stats_dx - 14
                d.rectangle([self._x(x - 10, "right"), 326, self._x(x, "right"), 764], fill=(70, 80, 78))
        for k in range(max(len(s.team), len(s.damage))):
            x, y = self._x(H.TEAM_X + self.stats_dx, "right"), H.TEAM_Y0 + k * H.TEAM_PITCH
            if k < len(s.team):
                stars = s.stars[k] if k < len(s.stars) else 1
                edge = {1: (80, 60, 45), 2: (108, 127, 136), 3: (190, 150, 60) if k % 2 else (96, 76, 38)}[stars]    # 金框有深有浅
                star = (240, 200, 70) if stars == 3 else tuple(min(255, c + 60) for c in edge)
                d.rectangle([x - 18, y - 18, x + 17, y + 17], fill=edge)
                icon = Image.fromarray(pattern(s.team[k])[..., :3]).resize((28, 28), Image.LANCZOS)
                image.paste(icon, (round(x - 14), round(y - 14)))
                for i in range(stars):
                    sx = x + (i - (stars - 1) / 2) * 10
                    d.rectangle([sx - 4, y + 11, sx + 3, y + 17], fill=star)
            if k < len(s.damage):
                self._digits(d, 1808, y, s.damage[k], 12, "right")

    def _count(self, d: ImageDraw.ImageDraw, on: int, cap: int) -> None:
        """棋盘上的大字“6/6”：满员时是深色的，没满时发蓝光；左边有个头盔图标，两位数时整个更宽。"""
        text = f"{on}/{cap}"
        x0, x1, helmet = {3: (904, 1125, 878), 4: (865, 1162, 838), 5: (836, 1203, 798)}[len(text)]
        fill = (12, 16, 20) if on >= cap else (120, 200, 255)
        d.rounded_rectangle([self._x(helmet - 70, "center"), 236, self._x(helmet, "center"), 308], 20, fill=fill)
        size = next(n for n in range(60, 140) if font(n).getbbox("8")[3] - font(n).getbbox("8")[1] >= 68)
        widths = [font(size).getlength(c) for c in text]
        space = (x1 - x0 - sum(widths)) / (len(text) - 1)
        x = x0
        for c, w in zip(text, widths):
            self._text(d, x + w / 2, 272, c, size, fill=fill)
            x += w + space

    def _lobby(self, s: Screen) -> np.ndarray:
        """回到大厅：没有回合数。右边碰巧有个数字，像自己的血量。"""
        image = self.arena.copy()
        self._digits(ImageDraw.Draw(image), 1808, (H.HEALTH.y0 + H.HEALTH.y1) / 2 + (s.health[1] - 1) * H.HEALTH_PITCH, s.health[0], 16, "right")
        return np.asarray(image)

    def _result(self, s: Screen) -> np.ndarray:
        """结算页：每人一行，自己那行的底是金色的；最多显示 8 个头像，更多时第 8 格写“+几”。"""
        image = Image.new("RGB", (self.width, HEIGHT), (17, 24, 28))
        d = ImageDraw.Draw(image)
        title = lambda d: self._text(d, 334, 28, f"{ordinal(s.place)} PLACE", 28, fill=(187, 155, 72))  # noqa: E731
        if self.page_title:
            title(d)
        for k in range(H.PLAYERS):
            y = H.RESULT_Y0 + k * H.RESULT_ROW
            own = k == s.place - 1
            d.rectangle([self._x(240, "center"), y - 33, self._x(1700, "center"), y + 33], fill=(134, 128, 24) if own else (42, 66, 48))
            board = s.final if own else tuple(self.snap.units)[k:k + 6]
            for i, ident in enumerate(board if len(board) <= H.RESULT_SLOTS else board[:H.RESULT_SLOTS - 1]):
                icon = Image.fromarray(pattern(ident)[..., :3]).resize((62, 62), Image.LANCZOS)
                x = self._x(H.RESULT_X0 + i * H.RESULT_PITCH, "center")
                image.paste(icon, (round(x - 31), round(y - 31)))
                stars = s.stars[i] if own and i < len(s.stars) else 1
                for j in range(stars if stars > 1 else 0):                               # 星星在上沿，一星不画
                    sx = x + (j - (stars - 1) / 2) * H.RESULT_STAR_PITCH
                    d.rectangle([sx - 4, y - 36, sx + 4, y - 28], fill=(186, 152, 67) if stars == 3 else (165, 178, 175))
                worn = s.worn[i] if own and i < len(s.worn) else ()
                for j, one in enumerate(worn):                                           # 装备压着头像的下沿
                    small = Image.fromarray(pattern(one)[..., :3]).resize((22, 22), Image.LANCZOS)
                    ix = x + (j - (len(worn) - 1) / 2) * H.RESULT_ITEM_PITCH
                    image.paste(small, (round(ix - 11), round(y + H.RESULT_ITEM_DY - 11)))
            if len(board) > H.RESULT_SLOTS:
                self._text(d, 1346, y, f"+{len(board) - H.RESULT_SLOTS + 1}", 20)
        if self.page != 1:
            image = Image.fromarray(put(np.asarray(image), Place(self.page)))
        d = ImageDraw.Draw(image)
        if not self.page_title:
            title(d)
        if self.card:
            d.rectangle([90, 4, 560, 60], fill=(16, 18, 30))
            self._text(d, 330, 32, "RANK 36  4.5 AVG. PLACE", 24)
        return np.asarray(image)

    def _traits(self, d: ImageDraw.ImageDraw, panel: TraitPanel, aside: float = 0) -> None:
        for r, row in enumerate(panel.rows):
            y = H.TRAIT_Y0 + r * H.TRAIT_PITCH
            d.rectangle([60 + aside, y - 22, 300 + aside, y + 26], fill=(22, 28, 34))
            d.regular_polygon((87 + aside, y + 3, 21), 6, 30, fill=(96, 70, 40) if row.active else (52, 58, 62),
                              outline=(150, 128, 92) if row.active else (112, 118, 120), width=2)        # 羁绊图标，边框亮一点
            x = aside + (H.TRAIT_ACTIVE_X if row.active else H.TRAIT_IDLE_X)
            self._text(d, x, y, self.snap.name(row.trait), 17, "left", "lm")
            points = self.snap.traits[row.trait].breakpoints
            if row.active:
                d.rectangle([108 + aside, y - 14, 133 + aside, y + 24], fill=(120, 80, 30))
                self._digits(d, 121 + aside, y + 7, row.count, 13, "left")
            else:
                self._text(d, x, y + 18, f"{row.count}/{points[0]}", 15, "left", "lm")
        if panel.hidden:
            self._text(d, 85 + aside, 759, f"{panel.hidden}+", 20, "left")

    def _bar(self, d: ImageDraw.ImageDraw, s: Screen) -> None:
        def box(b: H.Box, fill) -> None:
            d.rectangle([self._x(b.x0, "bar"), b.y0, self._x(b.x1, "bar") - 1, b.y1 - 1], fill=fill)

        box(H.Box(262, 872, H.SHOP_X0 + 5 * H.SHOP_PITCH + 6, 1080), (15, 30, 30))
        box(H.Box(900, 876, 1010, 918), (22, 33, 34))
        self._text(d, 281, 896, f"Lvl. {s.level}", 22, "bar", "lm")
        self._text(d, 418, 896, f"{s.xp[0]}/{s.xp[1]}", 18, "bar")
        self._digits(d, 976, 897, s.gold, 15, "bar")
        for k, ident in enumerate(s.shop):
            x = H.SHOP_X0 + k * H.SHOP_PITCH
            box(H.Box(x - 11, 920, x + 192, 1080), (3, 5, 5))
            if not ident:
                continue
            color = H.SHOP_COLORS[self.snap.units[ident].cost]
            if k in s.lit:
                color = tuple(round(0.87 * c + 46) for c in color)
            edge = tuple(round(1.2 * c) for c in color)                                             # 名字条，有两个像素的亮边
            box(H.Box(x, 926, x + H.CARD_W, 1040), tuple(min(255, c + 50) for c in color))          # 英雄的画，下面是黑线
            box(H.Box(x, 1041, x + H.CARD_W, 1042), tuple(c // 4 for c in edge))                    # 黑线的第二行没有全黑
            box(H.Box(x, 1042, x + H.CARD_W, 1074), edge)
            box(H.Box(x + 2, 1044, x + H.CARD_W - 2, 1072), color)
            self._text(d, x + 10, 1059, self.snap.name(ident), 20, "bar", "lm")


# ---- 假录像 ------------------------------------------------------------------


class FakeVideo:
    """一连串 (停留几秒, 界面)，用起来和 video.Video 一样。"""

    def __init__(self, steps: Sequence[tuple[float, Screen]], painter: Painter) -> None:
        self.painter = painter
        self.steps: list[tuple[float, Screen]] = []
        t = 0.0
        for seconds, screen in steps:
            self.steps.append((t, screen))
            t += seconds
        self.duration = t
        self.start = 0.0                    # 从第几秒放起

    def frame(self, t: float) -> Frame:
        screen = next(s for start, s in reversed(self.steps) if start <= t + 1e-9)
        return Frame(self.painter(screen), t)

    def frames(self) -> Generator[Frame, float, None]:
        t = round(self.start, 3)
        while t < self.duration:
            wait = yield self.frame(t)
            t = round(t + (wait or 0.2), 3)


class Script:
    """一步一步写一局假对局：每次 wait() 说改了什么、停留几秒。买牌、刷新会自己算金币。"""

    def __init__(self, snap: Snapshot, table: TraitTable, *, extra: int = 0, **start) -> None:
        self.snap, self.table = snap, table
        self.extra = extra                  # 人口比等级多几个
        self.now = Screen(**start)
        self.steps: list[tuple[float, Screen]] = []

    def wait(self, seconds: float, **change) -> "Script":
        self.now = replace(self.now, **change)
        self.steps.append((seconds, self.now))
        return self

    def board(self, names: str, seconds: float = 1.0, *, fight: bool = False, emblems: Sequence[str] = (), **change) -> "Script":
        on = units(names)
        panel = trait_panel(on, self.snap, self.table, emblems=emblems)
        level = change.get("level", self.now.level)
        return self.wait(seconds, panel=panel, count=None if fight else (len(on), level + self.extra), **change)

    def buy(self, slot: int, seconds: float = 0.6) -> "Script":
        shop = list(self.now.shop)
        price = self.snap.units[shop[slot]].cost
        shop[slot] = ""
        return self.wait(seconds, shop=tuple(shop), gold=self.now.gold - price)

    def roll(self, names: str, seconds: float = 1.0, *, first_buy: int | None = None) -> "Script":
        """刷新商店。first_buy：刷新前一瞬间买了第几格（快到录像里看不到格子变空）。"""
        extra = self.snap.units[self.now.shop[first_buy]].cost if first_buy is not None else 0
        return self.wait(seconds, shop=units(names), gold=self.now.gold - 2 - extra)


__all__ = ["Script", "FakeVideo", "Painter", "Screen", "en", "english", "item", "pattern", "replace", "table", "trait_panel",
           "unit", "units", "zh"]
