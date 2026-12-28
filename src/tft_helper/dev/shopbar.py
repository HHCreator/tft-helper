"""购买框在画面哪里：底部那一条往左右挪了多少、看不看得见，五张牌各是几费。还有顶上的回合数在哪。

录像识别（vod/hud.py）和开发者功能的购买框标记（dev/shop.py）共用。标记看的是正在进行的对局，录像识别只处理录好的文件，
两边互不相干，所以共用的这几样单独放在这里。不依赖 Qt。

云顶之弈的独立客户端（2026-11 起）界面按画面高度缩放，所以位置都按“画面高 1080”来记。底部那一条（等级、金币、商店）
会整体左右挪动（中文客户端 67 像素，英文 0），要先用 find_shift() 对准：五张牌的名字条是纯色的，颜色只有几种（按费用），很好找。
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Callable, Iterable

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


Crop = Callable[[Box], np.ndarray]     # 裁出画面上的一块，大小和 1080p 时一样

STAGE = Box(763, 3, 812, 32)                     # “4-2”
STAGE_ONE = STAGE.moved(dx=57)                   # 第一阶段只有四回合，那一条更短，“1-3”靠右

SHOP_X0, SHOP_PITCH, SHOP_SLOTS, CARD_W = 483.0, 202.3, 5, 191.0
SHOP_NAME = Box(SHOP_X0 + 4, 1045, SHOP_X0 + 160, 1072, "bar")
SHOP_PATCH = Box(SHOP_X0 + 138, 1048, SHOP_X0 + 157, 1070, "bar")   # 名字条上没有字的一小块，看颜色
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


def patch_color(patch: np.ndarray) -> np.ndarray:
    return np.median(patch.reshape(-1, 3), axis=0)


def bar_shown(crop: Crop) -> bool:
    """底部那一条看不看得见。"""
    colors = [patch_color(crop(box)) for box, _ in BAR_PATCHES]
    wanted = [want for _, want in BAR_PATCHES]
    if not all(_close(color, want, BAR_TOLERANCE) for color, want in zip(colors, wanted)):
        return False
    return sum(c[1] - c[0] for c in colors) >= BAR_GREEN * sum(w[1] - w[0] for w in wanted)


def _close(color: np.ndarray, want: tuple[int, int, int], tolerance: float) -> bool:
    return float(np.linalg.norm(color - np.asarray(want, dtype=float))) <= tolerance


def shop_costs(crop: Crop) -> tuple[int | None, ...]:
    """五张卡各是几费（0 = 空格，None = 颜色对不上，比如正在翻牌）。"""
    return tuple(shop_cost(patch_color(crop(SHOP_PATCH.moved(k * SHOP_PITCH)))) for k in range(SHOP_SLOTS))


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


def shop_cost(color: np.ndarray, lit_tolerance: float = LIT_TOLERANCE) -> int | None:
    cost = int(shop_costs_of(color)[0])
    return cost if cost >= 0 else _lit_cost(np.asarray(color, dtype=float), lit_tolerance)


def _lit_cost(color: np.ndarray, tolerance: float) -> int | None:
    """带高亮的卡是几费。"""
    best: tuple[float, int] | None = None
    mine = color - color.mean()
    for cost, want in SHOP_COLORS.items():
        base = np.asarray(want, dtype=float)
        tint = base - base.mean()
        light = float(np.clip(mine @ tint / (tint @ tint), *LIT_LIGHT))
        white = color.mean() - light * base.mean()
        distance = float(np.linalg.norm(mine - light * tint))
        if distance <= tolerance and LIT_WHITE[0] <= white <= LIT_WHITE[1] and (best is None or distance < best[0]):
            best = (distance, cost)
    return best[1] if best else None


def find_shift(columns: np.ndarray, left_edge: float) -> float | None:
    """底部那一条往右挪了多少（像素，1080p）。商店里至少要有三张卡才找得准，找不到返回 None。

    columns 是名字条那么高的一条画面，每一列的颜色（N×3）；left_edge 是没挪的时候第一张卡从第几列开始。
    名字条左边暗、右边才是纯色，所以分两步：先看五张卡右侧那一小块的颜色对不对，再拿“卡是亮的、
    两张卡之间 10 像素的缝是暗的”找准确的位置。"""
    costs = shop_costs_of(columns)
    bright = np.concatenate([[0], np.cumsum(columns.max(axis=1) >= DARK)])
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
