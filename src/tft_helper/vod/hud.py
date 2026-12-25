"""录像画面里每样东西的位置。

云顶之弈的独立客户端（2026-11 起）界面按画面高度缩放，所以位置都按“画面高 1080”来记，别的分辨率先缩放到同样大小再认。
画面不是 16:9 时，左边的东西贴着左边，右边的贴着右边，其余跟着画面正中走。

位置是 2026-12-21 从 1080p 画面上量的，12-23 用一整局 1080p 录像（英文客户端）核对过。中文客户端和英文客户端布局一样，
只有底部那一条（等级、金币、商店）会整体左右挪动，每个录像要先用 find_bar() 对准一次：
商店五张卡的名字条是纯色的，颜色只有几种（按费用），很好找。

主播在录屏软件里把游戏画面缩小、拖动过的话，所有东西都会偏几个像素：偏了多少由 align.py 量，记在 Place 里。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from statistics import median
from typing import Iterable

import numpy as np

REF_W, REF_H = 1920, 1080


@dataclass(frozen=True)
class Box:
    """1080p 画面里的一块（像素）。anchor：left / right / center 跟着画面哪边走，bar 是底部那一条。"""

    x0: float
    y0: float
    x1: float
    y1: float
    anchor: str = "center"

    @property
    def size(self) -> tuple[int, int]:
        return round(self.x1 - self.x0), round(self.y1 - self.y0)

    def moved(self, dx: float = 0, dy: float = 0) -> "Box":
        return Box(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy, self.anchor)


# ---- 顶部 ----
STAGE = Box(763, 3, 812, 32)                     # “4-2”
STAGE_ONE = STAGE.moved(dx=57)                   # 第一阶段只有四回合，那一条更短，“1-3”靠右
CHOICE_HEADER = Box(820, 178, 1100, 228)         # 三选一界面最上面的“选择一个”
ITEMS_HEADER = Box(850, 831, 1070, 863)          # 选装备的面板从屏幕底部滑上来盖住商店，这是它上面的“选择一个”

# ---- 棋盘上 ----
UNIT_COUNT = Box(885, 226, 1140, 318)            # 备战时棋盘上的大字“6/6”
UNIT_COUNT_WIDE = Box(826, 226, 1214, 318)       # “10/10”更宽；都是一位数时，这个框会带进左边的头盔图标
AUGMENT_CENTER = (512.0, 245.0)                  # 自己已选海克斯那排小图标的正中
AUGMENT_PITCH = 37.75
AUGMENT_AWAY = 13.0                              # 去别人棋盘打的时候，这一排往右挪这么多

# ---- 左边：装备栏和羁绊栏 ----
# 第一格图标的正中，往下每格加 BENCH_PITCH。量到零点几个像素：对准画面要靠它，差半个像素，推到画面另一头就是两三个
BENCH_X, BENCH_Y0, BENCH_PITCH, BENCH_SLOTS = 32.6, 283.6, 54.0, 10
TRAITS = Box(102, 252, 266, 778, "left")         # 羁绊名字和下面那行小字
TRAIT_ROWS, TRAIT_Y0, TRAIT_PITCH = 9, 276.0, 53.0
TRAIT_ACTIVE_X = 137.0                           # 激活的羁绊名字从这里开始（左边留了人数）
TRAIT_IDLE_X = 113.0                             # 没激活的从这里开始
TRAIT_COUNT = Box(110, 270, 132, 296, "left")    # 第一行的人数；往下每行加 TRAIT_PITCH
TRAIT_HIDDEN = Box(66, 744, 104, 774, "left")    # 羁绊多于 9 个时最下面的“3+”

# ---- 右边：玩家列表 ----
HEALTH = Box(1783, 183, 1833, 223, "right")      # 自己排第一时的血量；排第几就往下加几个 HEALTH_PITCH
HEALTH_PITCH, PLAYERS = 80.0, 8
# 每回合打完，玩家列表换成最多 5 秒伤害统计：自己上场的英雄从上到下排（伤害高的在前），最多显示 9 个。
# 面板多宽每个录像不一样，里面的东西居中，头像跟着左右挪。头像左边有一条上下一样的底色，照它的右边沿找头像在哪一列
TEAM_X, TEAM_Y0, TEAM_PITCH, TEAM_ROWS = 1760.0, 350.0, 49.0, 9    # 第一个头像的中心，往下每行加 TEAM_PITCH
TEAM_SIDE, TEAM_EDGE = Box(1690, 350, 1790, 740, "right"), 1742.0  # 在哪一块里找那条底色；头像中心在 TEAM_X 时，它到哪里为止
TEAM_COLOR, TEAM_STRIPE = (21, 32, 33), 10       # 底色，和它至少有多宽
TEAM_FLAT, TEAM_CLOSE = 5.0, 18.0                # 实测起伏不到 3；颜色一般差不到 4，画面偏暗的录像差 12~14。找错了也不要紧，头像还得对得上
TEAM_FRAME = Box(1748, 333, 1772, 335, "right")  # 第一个头像边框的上沿，颜色说明几星
TEAM_STARS = Box(TEAM_X - 19, TEAM_Y0 + 9, TEAM_X + 19, TEAM_Y0 + 21, "right")     # 压在头像下沿的星星

# ---- 打完了 ----
PLACE = Box(760, 304, 1160, 356)                 # 出局时画面中间的大字“6TH PLACE”
RESULT_TOP = Box(140, 0, 480, 56)                # 结算页左上角：“6TH PLACE”在这里面
# 结算页每人一行，第几名就是第几行：头像从左往右，超过 8 个时只显示 7 个，后面写“+3”。
# 有的录像里整页朝左上角缩小了（量到过 0.94、0.86 倍），“6TH PLACE”不一定跟着缩，所以看头像在哪儿对得上（见 HudReader._page）
RESULT_X0, RESULT_PITCH, RESULT_SLOTS = 709.0, 86.3, 8
RESULT_Y0, RESULT_ROW = 130.5, 100.7
RESULT_MORE = Box(1322, 114, 1372, 147)          # 第一行的“+3”
RESULT_ITEM_DY, RESULT_ITEM_PITCH = 29.0, 21.6   # 装备在头像中心往下这么多，几件一起居中排
RESULT_STAR_DY, RESULT_STAR_PITCH = -31.8, 16.6  # 星星在头像上沿，也是居中排；一星不画

# ---- 底部那一条 ----
LEVEL = Box(276, 880, 350, 912, "bar")           # “6级” / “Lvl. 6”
XP = Box(392, 880, 446, 910, "bar")              # “20/36”
GOLD = Box(950, 880, 1002, 914, "bar")
SHOP_X0, SHOP_PITCH, SHOP_SLOTS, CARD_W = 483.0, 202.3, 5, 191.0
SHOP_LINE = 1040.75                              # 英雄的画和名字条之间有一道两个像素的黑线，这是它的正中，也量到零点几个像素
SHOP_NAME = Box(SHOP_X0 + 4, 1045, SHOP_X0 + 160, 1072, "bar")
SHOP_PATCH = Box(SHOP_X0 + 138, 1048, SHOP_X0 + 157, 1070, "bar")   # 名字条上没有字的一小块，看颜色
FREE_ROLLS = Box(386, 1012, 420, 1036, "bar")    # 刷新按钮上的免费次数
# 底部那一条自己的底色：看不见就说明在看别人的棋盘、三选一、选秀，或者画面切走了
BAR_PATCHES = (
    (Box(342, 885, 392, 905, "bar"), (15, 30, 30)),
    (Box(905, 882, 926, 912, "bar"), (22, 33, 34)),
)
BAR_TOLERANCE = 16.0
BAR_GREEN = 0.65           # 打开阵容规划器时整个画面蒙了一层灰，底色还差不多，但没这么绿了：也当成看不见

# 名字条的颜色 → 费用。卡上有时会扫过一道光，所以允许整体亮一些（SHOP_LIGHT），比的是颜色的比例
SHOP_COLORS = {
    1: (28, 40, 52),
    2: (18, 72, 45),
    3: (29, 61, 99),
    4: (113, 12, 94),
    5: (150, 86, 22),
}
SHOP_LIGHT = (0.85, 1.4)
SHOP_TOLERANCE = 15.0
# 阵容规划器里选中的英雄，在商店里带高亮：整张卡加了一层白光，减掉这层再比
LIT_LIGHT, LIT_WHITE, LIT_TOLERANCE = (0.8, 1.25), (0.0, 70.0), 10.0
GOLD_TOLERANCE = 40.0      # 五费是渐变的橙色，放宽一些
EMPTY = 14.0               # 比这还暗就是已经买走的空格
DARK = 34                  # 一列像素最亮的通道低于这个就算暗（卡之间的缝、空格）
MAX_BAR_SHIFT = 420


class Frame:
    """一帧画面（RGB）和它在录像里的时间（秒）。"""

    def __init__(self, image: np.ndarray, t: float = 0.0) -> None:
        self.image = image
        self.t = t
        self.scale = image.shape[0] / REF_H
        self.width = image.shape[1] / self.scale   # 换算成高 1080 以后有多宽


@dataclass(frozen=True)
class Place:
    """游戏画面在录像里摆在哪：缩放几倍，左上角往右、往下挪了几个像素（按画面高 1080 算）。"""

    zoom: float = 1.0
    dx: float = 0.0
    dy: float = 0.0


STRAIGHT = Place()


class Hud:
    """知道游戏画面摆在哪、底部那一条挪了多少，就能从任何一帧里裁出要的那块。"""

    def __init__(self, bar_dx: float = 0.0, place: Place = STRAIGHT) -> None:
        self.bar_dx = bar_dx
        self.place = place

    def zoomed(self, size: float) -> "Hud":
        """画面里有一页是朝游戏画面的左上角缩小（放大）着画的：按那一页的大小裁。"""
        return Hud(self.bar_dx, replace(self.place, zoom=self.place.zoom * size))

    def window(self, frame: Frame) -> tuple[int, int, int, int]:
        """整个游戏画面在录像里的位置（像素）：左、上、宽、高。拖出录像的部分也算在里面。"""
        s, k = frame.scale, self.place.zoom * frame.scale
        return round(self.place.dx * s), round(self.place.dy * s), round(frame.width * k), round(REF_H * k)

    def where(self, frame: Frame, box: Box) -> tuple[float, float, float, float]:
        """一块东西在录像里的位置（像素）：左、上、右、下。"""
        s, k, dx = frame.scale, self.place.zoom * frame.scale, self.offset(frame, box.anchor)
        left, top = self.place.dx * s, self.place.dy * s
        return left + (box.x0 + dx) * k, top + box.y0 * k, left + (box.x1 + dx) * k, top + box.y1 * k

    def offset(self, frame: Frame, anchor: str) -> float:
        extra = frame.width - REF_W
        if anchor == "left":
            return 0.0
        if anchor == "right":
            return extra
        return extra / 2 + (self.bar_dx if anchor == "bar" else 0.0)

    def crop(self, frame: Frame, box: Box) -> np.ndarray:
        """裁出一块，缩放成 1080p 时的大小。超出画面的地方是黑的。"""
        s = self.place.zoom * frame.scale
        w, h = box.size
        left, top, _, _ = self.where(frame, box)
        x0, y0 = round(left), round(top)
        x1, y1 = x0 + max(1, round(w * s)), y0 + max(1, round(h * s))
        fh, fw = frame.image.shape[:2]
        part = frame.image[max(0, y0):max(0, min(fh, y1)), max(0, x0):max(0, min(fw, x1))]
        if part.shape[:2] != (y1 - y0, x1 - x0):
            full = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
            top, left = max(0, -y0), max(0, -x0)
            full[top:top + part.shape[0], left:left + part.shape[1]] = part
            part = full
        if part.shape[:2] != (h, w):
            import cv2

            part = cv2.resize(part, (w, h), interpolation=cv2.INTER_AREA if s > 1 else cv2.INTER_CUBIC)
        return part

    def slip(self, frame: Frame, box: Box) -> tuple[float, float]:
        """crop() 只能从整数像素裁起：裁出来的比要的那块往右、往下多挪了多少（1080p 的像素，零点几个）。"""
        k = self.place.zoom * frame.scale
        left, top, _, _ = self.where(frame, box)
        return (round(left) - left) / k, (round(top) - top) / k

    def bar_visible(self, frame: Frame) -> bool:
        colors = [patch_color(self.crop(frame, box)) for box, _ in BAR_PATCHES]
        wanted = [want for _, want in BAR_PATCHES]
        if not all(_close(color, want, BAR_TOLERANCE) for color, want in zip(colors, wanted)):
            return False
        return sum(c[1] - c[0] for c in colors) >= BAR_GREEN * sum(w[1] - w[0] for w in wanted)

    def team_dxs(self, frame: Frame) -> list[float]:
        """右边正在显示伤害统计的话，头像那一列比 TEAM_X 往右多少：找到几条底色就有几种可能，靠右的在前；没在显示是空的。

        伤害统计展开成左右两栏时，头像左边隔着别的东西还有一条，更宽，但不是头像旁边那条。"""
        side = self.crop(frame, TEAM_SIDE).astype(np.float32)
        far = np.linalg.norm(np.median(side, axis=0) - np.asarray(TEAM_COLOR, np.float32), axis=1)
        flat = (side.std(axis=0).max(axis=1) <= TEAM_FLAT) & (far <= TEAM_CLOSE)
        ends = np.flatnonzero(np.diff(np.concatenate([[False], flat, [False]]).astype(int))).reshape(-1, 2)      # 每一段从哪列到哪列
        return [TEAM_SIDE.x0 + end - TEAM_EDGE for start, end in reversed(ends.tolist()) if end - start >= TEAM_STRIPE and end < len(flat)]

    def shop_costs(self, frame: Frame) -> tuple[int | None, ...]:
        """五张卡各是几费（0 = 空格，None = 颜色对不上，比如正在翻牌）。"""
        return tuple(
            shop_cost(patch_color(self.crop(frame, SHOP_PATCH.moved(k * SHOP_PITCH)))) for k in range(SHOP_SLOTS))


def patch_color(patch: np.ndarray) -> np.ndarray:
    return np.median(patch.reshape(-1, 3), axis=0)


def _close(color: np.ndarray, want: tuple[int, int, int], tolerance: float) -> bool:
    return float(np.linalg.norm(color - np.asarray(want, dtype=float))) <= tolerance


def shop_costs_of(colors: np.ndarray) -> np.ndarray:
    """一串颜色（N×3）各是几费：0 = 空格，-1 = 都对不上。"""
    colors = np.asarray(colors, dtype=float).reshape(-1, 3)
    out = np.full(len(colors), -1)
    left = np.full(len(colors), np.inf)
    for cost, want in SHOP_COLORS.items():
        base = np.asarray(want, dtype=float)
        light = np.clip(colors @ base / (base @ base), *SHOP_LIGHT)
        distance = np.linalg.norm(colors - light[:, None] * base, axis=1)
        hit = (distance <= (GOLD_TOLERANCE if cost == 5 else SHOP_TOLERANCE)) & (distance < left)
        out[hit], left[hit] = cost, distance[hit]
    out[np.linalg.norm(colors, axis=1) <= EMPTY] = 0
    return out


def shop_cost(color: np.ndarray) -> int | None:
    cost = int(shop_costs_of(color)[0])
    return cost if cost >= 0 else _lit_cost(np.asarray(color, dtype=float))


def _lit_cost(color: np.ndarray) -> int | None:
    """带高亮的卡是几费。"""
    best: tuple[float, int] | None = None
    mine = color - color.mean()
    for cost, want in SHOP_COLORS.items():
        base = np.asarray(want, dtype=float)
        tint = base - base.mean()
        light = float(np.clip(mine @ tint / (tint @ tint), *LIT_LIGHT))
        white = color.mean() - light * base.mean()
        distance = float(np.linalg.norm(mine - light * tint))
        if distance <= LIT_TOLERANCE and LIT_WHITE[0] <= white <= LIT_WHITE[1] and (best is None or distance < best[0]):
            best = (distance, cost)
    return best[1] if best else None


def find_bar(frame: Frame, place: Place = STRAIGHT) -> float | None:
    """底部那一条往右挪了多少（像素，1080p）。商店里至少要有三张卡才找得准，找不到返回 None。

    名字条左边暗、右边才是纯色，所以分两步：先看五张卡右侧那一小块的颜色对不对，再拿“卡是亮的、
    两张卡之间 10 像素的缝是暗的”找准确的位置。"""
    strip = Hud(place=place).crop(frame, Box(0, SHOP_NAME.y0 + 3, frame.width, SHOP_NAME.y1 - 3, "left"))
    columns = np.median(strip, axis=0)
    costs = shop_costs_of(columns)
    bright = np.concatenate([[0], np.cumsum(columns.max(axis=1) >= DARK)])
    left_edge = SHOP_X0 + (frame.width - REF_W) / 2
    patch = (SHOP_PATCH.x0 - SHOP_X0, SHOP_PATCH.x1 - SHOP_X0)
    best: tuple[float, list[int]] | None = None
    for dx in range(-MAX_BAR_SHIFT, MAX_BAR_SHIFT + 1):
        score, cards = 0.0, 0
        for k in range(SHOP_SLOTS):
            x0 = left_edge + dx + k * SHOP_PITCH
            seen = costs[max(0, round(x0 + patch[0])):max(0, round(x0 + patch[1]))]
            if x0 < 0 or x0 + SHOP_PITCH > len(columns) or len(seen) == 0:
                break
            values, counts = np.unique(seen, return_counts=True)
            cost = int(values[np.argmax(counts)])
            if cost < 0 or counts.max() < 0.6 * len(seen):
                break
            if cost > 0:
                cards += 1
                score += _share(bright, x0 + 1, x0 + CARD_W - 1)
            score -= _share(bright, x0 + CARD_W + 1, x0 + SHOP_PITCH - 1)
        else:
            if cards < 3:
                continue
            if best is None or score > best[0] + 0.02:
                best = (score, [dx])
            elif score >= best[0] - 0.02:
                best[1].append(dx)
    return float(median(best[1])) if best else None


def _share(total: np.ndarray, x0: float, x1: float) -> float:
    a, b = round(x0), max(round(x0) + 1, round(x1))
    return float(total[min(b, len(total) - 1)] - total[min(a, len(total) - 1)]) / (b - a)


def settle_bar(shifts: Iterable[float | None], agree: float = 3.0) -> float | None:
    """好几帧各找一次，取大家都同意的那个。至少两帧一致才算。"""
    found = sorted(s for s in shifts if s is not None)
    if not found:
        return None
    groups = [[x for x in found if abs(x - s) <= agree] for s in found]
    best = max(groups, key=len)
    return median(best) if len(best) >= 2 else None
