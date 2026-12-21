"""开发者功能：从游戏画面里认出装备栏里的散件和成装（模板匹配），不依赖 Qt。

装备栏在棋盘左边。先截游戏画面左下的一块（ITEM_REGION，按画面高度算，带鱼屏也对得上），
再拿 MetaTFT 的装备图标（小窗已经下载到图标缓存里了）去比：
1. 图标去掉一圈边（游戏里的图标带框），缩成几种大小，先用散件找出现在画面上图标是多大；
2. 再用这个大小找所有散件和成装，相似度够高的留下，离得太近的只算分数最高的那个。
位置和大小都是猜的，要用真实的游戏截图校准（⋯ 菜单“保存识别截图”存下来的图）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image

# 截取的范围（占画面高度的比例）：左右相对画面中心，上下相对画面顶部
ITEM_REGION = (-0.85, 0.40, -0.30, 0.88)
# 1080p 画面上装备图标（去掉边框后）可能的边长
ICON_SIZES = (24, 28, 32, 36, 40)
# 图标去掉多少边（每边占边长的比例）
TRIM = 0.12
THRESHOLD = 0.78
# 两个认出的图标中心离得比这个近（占图标边长的比例），就是同一个
SAME_SPOT = 0.6
MAX_PER_ITEM = 9
REFERENCE_HEIGHT = 1080


@dataclass(frozen=True)
class Found:
    item: str
    x: int       # 图标中心（截取范围里的像素）
    y: int
    size: int
    score: float


def region(game_width: int, game_height: int) -> tuple[int, int, int, int]:
    """装备栏大概在哪（游戏画面里的像素）：左、上、右、下。"""
    x0, y0, x1, y1 = ITEM_REGION
    center = game_width / 2
    left = max(0, round(center + x0 * game_height))
    right = min(game_width, round(center + x1 * game_height))
    return left, round(y0 * game_height), max(left + 1, right), round(y1 * game_height)


def load_icon(path: Path) -> np.ndarray | None:
    try:
        with Image.open(path) as im:
            return np.asarray(im.convert("RGB"))
    except (OSError, ValueError):
        return None


def trim(icon: np.ndarray) -> np.ndarray:
    h, w = icon.shape[:2]
    dy, dx = round(h * TRIM), round(w * TRIM)
    return icon[dy:h - dy, dx:w - dx]


class ItemMatcher:
    """icons：装备 id → 图标（RGB 数组）。components 是散件的 id（先用它们找图标大小）。"""

    def __init__(self, icons: dict[str, np.ndarray], components: Iterable[str]) -> None:
        import cv2

        self._cv2 = cv2
        self.icons = {k: trim(v) for k, v in icons.items()}
        self.components = [c for c in components if c in self.icons]
        self._cache: dict[tuple[str, int], np.ndarray] = {}
        self.size: int | None = None   # 上次认出东西时图标的大小：下次先用它，认不出再重新找

    def _template(self, item: str, size: int) -> np.ndarray:
        key = (item, size)
        if key not in self._cache:
            self._cache[key] = self._cv2.resize(self.icons[item], (size, size), interpolation=self._cv2.INTER_AREA)
        return self._cache[key]

    def _scores(self, image: np.ndarray, item: str, size: int) -> np.ndarray | None:
        if image.shape[0] < size or image.shape[1] < size:
            return None
        return self._cv2.matchTemplate(image, self._template(item, size), self._cv2.TM_CCOEFF_NORMED)

    def best_size(self, image: np.ndarray, game_height: int) -> int | None:
        """散件图标在画面上是多大：每种大小下所有散件的最高相似度，取最高的那个大小。"""
        best: tuple[float, int] | None = None
        for base in ICON_SIZES:
            size = max(8, round(base * game_height / 1080))
            top = max((float(s.max()) for s in (self._scores(image, c, size) for c in self.components) if s is not None),
                      default=-1.0)
            if best is None or top > best[0]:
                best = (top, size)
        return best[1] if best and best[0] >= THRESHOLD else None

    def find(self, image: np.ndarray, game_height: int, items: Iterable[str] | None = None) -> list[Found]:
        """截图（RGB 数组）里认出的装备。比 1080p 大的画面先缩到 1080p（快很多），坐标再换回来。"""
        scale = 1.0
        if game_height > REFERENCE_HEIGHT:
            scale = REFERENCE_HEIGHT / game_height
            h, w = image.shape[:2]
            image = self._cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))),
                                     interpolation=self._cv2.INTER_AREA)
            game_height = REFERENCE_HEIGHT
        items = list(items if items is not None else self.icons)
        found = self._find(image, self.size, items) if self.size else []
        if not found:
            self.size = self.best_size(image, game_height)
            found = self._find(image, self.size, items) if self.size else []
        if scale != 1.0:
            found = [Found(f.item, round(f.x / scale), round(f.y / scale), round(f.size / scale), f.score) for f in found]
        return found

    def _find(self, image: np.ndarray, size: int, items: list[str]) -> list[Found]:
        candidates: list[Found] = []
        for item in items:
            if item not in self.icons:
                continue
            scores = self._scores(image, item, size)
            if scores is None:
                continue
            ys, xs = np.nonzero(scores >= THRESHOLD)
            order = np.argsort(-scores[ys, xs])[: MAX_PER_ITEM * 20]
            for k in order:
                y, x = int(ys[k]), int(xs[k])
                candidates.append(Found(item, x + size // 2, y + size // 2, size, round(float(scores[y, x]), 3)))
        candidates.sort(key=lambda f: f.score, reverse=True)
        kept: list[Found] = []
        for f in candidates:
            if all(abs(f.x - k.x) > SAME_SPOT * size or abs(f.y - k.y) > SAME_SPOT * size for k in kept):
                kept.append(f)
        return kept


def count(found: Iterable[Found]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in found:
        counts[f.item] = min(MAX_PER_ITEM, counts.get(f.item, 0) + 1)
    return counts
