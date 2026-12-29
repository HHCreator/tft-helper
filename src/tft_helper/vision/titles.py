"""海克斯三选一：直接看三张卡写名字的那三小块，一出现就认。

整条横带先找字再认字（augments.py）一次要零点几秒，平时只能隔一两秒来一次，卡片出来以后要等。
三张卡的位置是固定的：名字在卡片正中，底是近乎黑的，字是亮的。所以每次轮询先看这三小块像不像“黑底上一行亮字”
（不到一毫秒），像才认，而且不用找字，三行一起几十毫秒。认出来的还是当成几行字交给 augments.py 的 detect_cards，
怎么算三选一、第三张在哪、同名的分辨都和原来一样。

位置都是画面高度的比例，左右从画面正中往两边算。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np
from PIL import Image

from tft_helper.vision.augments import Band
from tft_helper.vision.ocr import OcrLine
from tft_helper.vision.screen import Rect

# 相邻两张卡中心的距离、名字那一行的中心
SPACING = 0.398
TITLE_Y = 0.505
SLOTS = (-1, 0, 1)
# 截的那一条：名字上下留了余量，窗口化时差几个像素也在里面
TOP, BOTTOM = 0.470, 0.540
# 一张卡中间没有花边的那一段，从卡片正中往两边各多宽
HALF_WIDTH = 0.122
# 名字一般有多宽（从卡片正中往两边）：我们的小窗盖到这里就算挡住了
NAME_HALF_WIDTH = 0.07
# 比 DARK 暗的算底，比 BRIGHT 亮的算字（0~255）；底至少占多少，字占多少
DARK, BRIGHT = 70, 140
MIN_DARK = 0.55
INK = (0.004, 0.25)
# 一行字多高（占画面高度的比例）；两段亮的行中间空得不到这么多就算一行（中文笔画会断开）
LINE_HEIGHT = (0.009, 0.034)
LINE_GAP = 0.003
# 名字中心离 TITLE_Y 最多差多少
LINE_OFF = 0.018
# 认字前四周多留一点
PAD_X, PAD_Y = 0.008, 0.005


@dataclass(frozen=True)
class TitleSpot:
    """一张卡写名字的地方：横带里的像素。"""

    slot: int
    x0: int
    y0: int
    x1: int
    y1: int


def title_strip(game_width: int, game_height: int) -> Band:
    """要截的那一条在游戏画面里的位置。"""
    half = round(game_height * (SPACING + HALF_WIDTH))
    center = game_width // 2
    left, right = max(0, center - half), min(game_width, center + half)
    top, bottom = round(game_height * TOP), round(game_height * BOTTOM)
    return Band(left, top, right - left, bottom - top)


def slot_span(slot: int, game_width: int, game_height: int) -> tuple[int, int]:
    """第 slot 张卡（-1、0、1）的左右，游戏画面里的像素。"""
    center = game_width / 2 + slot * SPACING * game_height
    return round(center - HALF_WIDTH * game_height), round(center + HALF_WIDTH * game_height)


def slot_cell(slot: int, strip: Band, game: Rect) -> tuple[int, int, int, int]:
    """第 slot 张卡在截下来的那一条里占哪一格：左、上、右、下。"""
    x0, x1 = slot_span(slot, game.width, game.height)
    return min(max(0, x0 - strip.left), strip.width), 0, min(max(0, x1 - strip.left), strip.width), strip.height


def title_rect(slot: int, game: Rect) -> Rect:
    """第 slot 张卡的名字大概在屏幕上哪一块（物理像素）：我们自己的窗口有没有盖住它。"""
    center = game.left + game.width / 2 + slot * SPACING * game.height
    half, high = NAME_HALF_WIDTH * game.height, LINE_OFF * game.height
    return Rect(round(center - half), round(game.top + TITLE_Y * game.height - high), round(2 * half), round(2 * high))


def find_spots(image: Image.Image, strip: Band, game_width: int, game_height: int) -> list[TitleSpot]:
    """截下来的那一条里，哪几张卡的位置上是“黑底上一行亮字”。平时的棋盘、打架的画面里一般一个都没有。"""
    gray = np.asarray(image.convert("L"))
    spots = []
    for slot in SLOTS:
        x0, x1 = (min(max(0, x - strip.left), strip.width) for x in slot_span(slot, game_width, game_height))
        if x1 - x0 < HALF_WIDTH * game_height:      # 太窄的窗口，这张卡大半在画面外
            continue
        rows = _line_rows(gray[:, x0:x1], game_height, strip.top)
        if rows is None:
            continue
        y0, y1 = rows
        columns = np.flatnonzero((gray[y0:y1, x0:x1] > BRIGHT).any(axis=0))
        pad_x, pad_y = round(PAD_X * game_height), max(1, round(PAD_Y * game_height))
        spots.append(TitleSpot(slot, x0 + max(0, int(columns[0]) - pad_x), max(0, y0 - pad_y),
                               x0 + min(x1 - x0, int(columns[-1]) + 1 + pad_x), min(gray.shape[0], y1 + pad_y)))
    return spots


def _line_rows(cell: np.ndarray, game_height: int, top: int) -> tuple[int, int] | None:
    """这张卡上名字那一行的上下（横带里的像素），看着不像时是 None。"""
    if float((cell < DARK).mean()) < MIN_DARK:
        return None
    bright = cell > BRIGHT
    if not INK[0] <= float(bright.mean()) <= INK[1]:
        return None
    lit = np.flatnonzero(bright.sum(axis=1) >= max(1, round(0.0015 * game_height)))
    if not len(lit):
        return None
    gap = max(1, round(LINE_GAP * game_height))
    parts = np.split(lit, np.flatnonzero(np.diff(lit) > gap) + 1)
    best = None
    for part in parts:
        y0, y1 = int(part[0]), int(part[-1]) + 1
        off = abs((y0 + y1) / 2 + top - TITLE_Y * game_height)
        if LINE_HEIGHT[0] * game_height <= y1 - y0 <= LINE_HEIGHT[1] * game_height and off <= LINE_OFF * game_height:
            if best is None or off < best[0]:
                best = (off, y0, y1)
    return best[1:] if best else None


def read_spots(image: Image.Image, spots: Sequence[TitleSpot],
               read_rows: Callable[[Sequence[np.ndarray]], list[tuple[str, float]]]) -> list[OcrLine]:
    """认这几行字，坐标是横带里的像素。"""
    picture = np.asarray(image.convert("RGB"))
    texts = read_rows([picture[s.y0:s.y1, s.x0:s.x1] for s in spots])
    return [OcrLine(text, s.x0, s.y0, s.x1 - s.x0, s.y1 - s.y0, score) for s, (text, score) in zip(spots, texts) if text]
