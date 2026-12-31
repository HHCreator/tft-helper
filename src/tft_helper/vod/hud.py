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

import numpy as np

# 购买框、回合数在哪，几费怎么看，和开发者功能的购买框标记共用（见 dev/shopbar.py）
from tft_helper.dev.shopbar import (  # noqa: F401  （别的文件从这里拿）
    BAR_PATCHES,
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
    settle_bar,
    shop_costs,
    shop_costs_of,
)

# ---- 顶部（回合数在哪见 dev/shopbar.py） ----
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
# 超过 10 件时右边再打开一列，第 11 件放这一列最上面，往下和第一列对齐；原来的 10 件不动。少到 10 件又收起来。
# 开着的时候，整个羁绊栏（图标、人数、名字）往右挪 TRAITS_ASIDE，上下不动
BENCH_MORE, TRAITS_ASIDE = 57.0, 54.0
BENCH_SIDES, SIDE_BRIGHT = (67, 111), 18.0       # 第二列格子的左右边框在哪两列像素；比格子外面亮这么多就是开着：量到关着最高 13，开着最低 23
TRAITS = Box(102, 252, 266, 778, "left")         # 羁绊名字和下面那行小字
TRAIT_ROWS, TRAIT_Y0, TRAIT_PITCH = 9, 276.0, 53.0
TRAIT_ACTIVE_X = 137.0                           # 激活的羁绊名字从这里开始（左边留了人数）
TRAIT_IDLE_X = 113.0                             # 没激活的从这里开始
TRAIT_COUNT = Box(110, 270, 132, 296, "left")    # 第一行的人数；往下每行加 TRAIT_PITCH
TRAIT_NEED = Box(108, 284, 158, 304, "left")     # 没激活的，名字下面那行小字“1/3”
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
# 点开别人的棋盘：他那一行整行往左挪 19 个像素，屏幕最右边同一高度多一个朝左的金色三角；羁绊栏、装备栏换成他的，位置不变。
# 购买框换成一个蓝色的大按钮，可是选秀的时候也是，所以照三角认。三角的尖离屏幕右边约 21.5 个像素，往右每走一个像素上下各宽一个，
# 右边被屏幕切掉；尖上偏白，往里越来越金。录像的摆放（Place）只要差千分之一，靠右边裁的这一条就会偏两三个像素，所以左右也要挪着找。
# 自己那一行头像的金圈、连胜的火圈、他自己头像的边也是金色，会伸进这一条的左边，所以要看形状
ARROW = Box(1894, 140, 1920, 820, "right")
FACE = Box(1843, -18, 1879, 18, "right")         # 他的头像，正中和三角一样高：照三角的高度往下挪
NAME = Box(1660, -13, 1800, 13, "right")         # 他的名字，靠右写，再往右是血量

# ---- 打完了 ----
PLACE = Box(760, 304, 1160, 356)                 # 出局时画面中间的大字“6TH PLACE”
PLACE_FIRST = Box(760, 153, 1160, 205)           # 得了第一名的写得高一截
RESULT_TOP = Box(140, 0, 480, 56)                # 结算页左上角：“6TH PLACE”在这里面
# 结算页每人一行，第几名就是第几行：头像从左往右，超过 8 个时只显示 7 个，后面写“+3”。
# 有的录像里整页朝左上角缩小了（量到过 0.94、0.86 倍），“6TH PLACE”不一定跟着缩，所以看头像在哪儿对得上（见 HudReader._page）
RESULT_X0, RESULT_PITCH, RESULT_SLOTS = 709.0, 86.3, 8
RESULT_Y0, RESULT_ROW = 130.5, 100.7
RESULT_BACK = Box(747, 113, 757, 148)            # 第一行前两个头像中间，露出这一行的底色
RESULT_MORE = Box(1322, 114, 1372, 147)          # 第一行的“+3”
RESULT_ITEM_DY, RESULT_ITEM_PITCH = 29.0, 21.6   # 装备在头像中心往下这么多，几件一起居中排
RESULT_STAR_DY, RESULT_STAR_PITCH = -31.8, 16.6  # 星星在头像上沿，也是居中排；一星不画

# ---- 底部那一条 ----
LEVEL = Box(276, 880, 350, 912, "bar")           # “6级” / “Lvl. 6”
XP = Box(392, 880, 446, 910, "bar")              # “20/36”
GOLD = Box(950, 880, 1002, 914, "bar")
SHOP_LINE = 1040.75                              # 英雄的画和名字条之间有一道两个像素的黑线，这是它的正中，也量到零点几个像素
FREE_ROLLS = Box(386, 1012, 420, 1036, "bar")    # 刷新按钮上的免费次数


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
        return bar_shown(lambda box: self.crop(frame, box))

    def two_columns(self, frame: Frame) -> bool:
        """装备超过 10 件，装备栏的第二列开着：每一格左右的边框都比格子外面亮。

        关着时这里是羁绊图标，它的边也亮，可是不会左右两边正好都比外面亮，所以每一格取两边里小的那个。"""
        left, right = BENCH_SIDES
        slot = Box(left - 6, BENCH_Y0 - 14, right + 7, BENCH_Y0 + 14, "left")
        over, a, b = [], 6, 6 + right - left
        for k in range(BENCH_SLOTS):
            line = self.crop(frame, slot.moved(dy=k * BENCH_PITCH)).mean(axis=(0, 2))
            over.append(min(line[a - 1:a + 2].max() - line[a - 5:a - 2].mean(), line[b - 1:b + 2].max() - line[b + 3:b + 6].mean()))
        return float(np.median(over)) > SIDE_BRIGHT

    def traits_dx(self, frame: Frame) -> float:
        """羁绊栏往右挪了多少：装备栏的第二列开着时，给它让位置。"""
        return TRAITS_ASIDE if self.two_columns(frame) else 0.0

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
        return shop_costs(lambda box: self.crop(frame, box))


def find_bar(frame: Frame, place: Place = STRAIGHT) -> float | None:
    """底部那一条往右挪了多少（像素，1080p）。商店里至少要有三张卡才找得准，找不到返回 None。"""
    strip = Hud(place=place).crop(frame, Box(0, SHOP_NAME.y0 + 3, frame.width, SHOP_NAME.y1 - 3, "left"))
    return find_shift(np.median(strip, axis=0), SHOP_X0 + (frame.width - REF_W) / 2)
