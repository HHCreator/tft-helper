"""录像里的游戏画面摆得正不正：缩小了多少、往哪边挪了几个像素。

有的主播在录屏软件里把游戏画面稍微缩小、拖动过，每样东西就都偏几个像素：大一点的字还认得出来，小图标和羁绊那几行小字就不行了。
有几样东西在标准画面上的位置是知道的，看它们实际偏了多少，就能算出整张画面缩了几倍、挪了多少：
装备栏里的图标，每回合打完那几秒伤害统计里的头像（只看上下，左右每个录像不一样），和最下面商店名字条上的那道黑线。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from tft_helper.vod.hud import (
    BENCH_PITCH,
    BENCH_SLOTS,
    BENCH_X,
    BENCH_Y0,
    REF_H,
    REF_W,
    SHOP_LINE,
    SHOP_PATCH,
    SHOP_PITCH,
    SHOP_SLOTS,
    STRAIGHT,
    TEAM_PITCH,
    TEAM_ROWS,
    TEAM_X,
    TEAM_Y0,
    Box,
    Frame,
    Hud,
    Place,
    shop_costs_of,
)
from tft_helper.vod.icons import ItemIcons, UnitIcons

REACH = 16                    # 最多偏几个像素还找得到。装备栏一格 54 像素、头像一行 49 像素，再远就分不清是哪一格的了
AGREE = 1.5                   # 同一处看了好几次，和中位数差这么多以内的才算数
LEAST = 2                     # 同一处至少要有几次是一致的
SPREAD = 300.0                # 量到的东西至少隔这么远，才算得出缩放
STILL = 1.5                   # 整张画面哪里都偏不到这么多，就当成没偏：差的那一点多半是没量准
ENOUGH = 40                   # 装备图标找到这么多个就不用再找了
LINE = 5                      # 名字条上那道黑线最多几行


@dataclass(frozen=True)
class Mark:
    """标准位置在 (x, y) 的一样东西，实际往右、往下偏了多少，几次看法一致。左右偏了多少看不出来的，dx 是 None。"""

    name: str
    x: float
    y: float
    dx: float | None
    dy: float
    count: int

    def __str__(self) -> str:
        across = "" if self.dx is None else f"右 {self.dx:+.1f} "
        return f"{self.name}（{self.x:.0f}, {self.y:.0f}）{across}下 {self.dy:+.1f}，{self.count} 次"


class Ruler:
    """一帧一帧地量，最后算出画面是怎么摆的。"""

    def __init__(self, items: ItemIcons | None = None, faces: UnitIcons | None = None) -> None:
        """items 是装备栏的图标，faces 是伤害统计里的头像。"""
        self.items = items
        self.faces = faces
        self._seen: dict[tuple[str, float, float], list[tuple[float | None, float]]] = {}
        self._items = 0

    def look(self, frame: Frame, bar_dx: float) -> None:
        """量一帧。bar_dx 是在这一帧上 find_bar() 找到的。"""
        hud = Hud(bar_dx)
        for x, y in _shop_lines(hud, frame):
            self._add("名字条", x, SHOP_LINE, None, y - SHOP_LINE)
        if self.items and self._items < ENOUGH:
            for k in range(BENCH_SLOTS):
                y = BENCH_Y0 + k * BENCH_PITCH
                off = self.items.find(hud, frame, BENCH_X, y, REACH, "left")
                if off:
                    self._items += 1
                    self._add("装备栏", BENCH_X, y, *off)
        right = hud.team_dx(frame) if self.faces else None
        if right is not None:
            for k in range(TEAM_ROWS):
                y = TEAM_Y0 + k * TEAM_PITCH
                off = self.faces.find(hud, frame, TEAM_X + right, y, REACH)
                if off:
                    self._add("伤害统计", TEAM_X, y, None, off[1])

    def _add(self, name: str, x: float, y: float, dx: float | None, dy: float) -> None:
        self._seen.setdefault((name, x, y), []).append((dx, dy))

    def marks(self) -> list[Mark]:
        """每一处偏了多少：看了好几次的取中位数，几次看法不一致的那处不要。"""
        out = []
        for (name, x, y), seen in sorted(self._seen.items(), key=lambda one: one[0]):
            middle = float(np.median([dy for _, dy in seen]))
            good = [(dx, dy) for dx, dy in seen if abs(dy - middle) <= AGREE]
            if len(good) < LEAST or 2 * len(good) <= len(seen):
                continue
            across = [dx for dx, _ in good if dx is not None]
            out.append(Mark(name, x, y, float(np.median(across)) if across else None, float(np.median([dy for _, dy in good])),
                            len(good)))
        return out

    def place(self) -> Place:
        """画面怎么摆的。没怎么偏、或者量不出来时是 STRAIGHT。"""
        marks = self.marks()
        icons = [m for m in marks if m.dx is not None]
        if not marks:
            return STRAIGHT
        # 偏了多少 = (缩放 - 1) × 标准位置 + 挪了多少；左右、上下是同一个缩放。看的次数多的算得重一点
        rows, off = [], []
        for m in marks:
            weight = min(m.count, 9) ** 0.5
            rows.append((m.y * weight, 0.0, weight))
            off.append(m.dy * weight)
            if m.dx is not None:
                rows.append((m.x * weight, weight, 0.0))
                off.append(m.dx * weight)
        tall = max(m.y for m in marks) - min(m.y for m in marks)
        wide = max(m.x for m in icons) - min(m.x for m in icons) if icons else 0.0
        if icons and (tall >= SPREAD or wide >= SPREAD):
            grow, dx, dy = (float(v) for v in np.linalg.lstsq(np.asarray(rows), np.asarray(off), rcond=None)[0])
        else:                              # 看到的都挤在一处，算不出缩放，只知道挪了多少
            grow, dx = 0.0, float(np.median([m.dx for m in icons])) if icons else 0.0
            dy = float(np.median([m.dy for m in marks]))
        corners = [grow * at + shift for size, shift in ((REF_W, dx), (REF_H, dy)) for at in (0, size)]
        return Place(1 + grow, dx, dy) if max(map(abs, corners)) >= STILL else STRAIGHT


def _shop_lines(hud: Hud, frame: Frame) -> list[tuple[float, float]]:
    """每张卡的名字条上面那道黑线：（这张卡在哪一列, 黑线的正中在第几行，能分出零点几个像素）。"""
    start, middle = SHOP_LINE - REACH - 4, (SHOP_PATCH.y0 + SHOP_PATCH.y1) / 2
    out = []
    for k in range(SHOP_SLOTS):
        patch = SHOP_PATCH.moved(k * SHOP_PITCH)
        box = Box(patch.x0, start, patch.x1, middle, patch.anchor)
        rows = np.median(hud.crop(frame, box), axis=1)
        if shop_costs_of(rows[-1])[0] <= 0:                 # 空格子，或者正在翻牌
            continue
        light = rows.max(axis=1)
        dark = np.clip(1 - light / (light[-1] / 2), 0, None)          # 比名字条暗一半以上的才算黑
        below = np.flatnonzero(dark)
        if not len(below):
            continue
        first = end = int(below[-1])
        while first and dark[first - 1]:
            first -= 1
        if first and end - first < LINE:                    # 一直黑上去的是英雄的画
            weight = dark[first:end + 1]
            line = first + 0.5 + float(weight @ np.arange(len(weight)) / weight.sum())
            out.append((patch.x0, start + line + hud.slip(frame, box)[1]))
    return out
