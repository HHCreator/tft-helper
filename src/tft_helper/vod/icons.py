"""小图标的比对：装备栏里的装备、棋盘边上自己已选的海克斯、伤害统计和结算页上的英雄头像。

图标从 MetaTFT 的图床下载一次，存在缓存文件夹里（和 tools/mtft.py 的缓存放一起）。
比对用归一化的相关系数（1 = 一模一样），位置和大小都是固定的，只在周围一两个像素里找最像的。

装备的光明版和普通版共用一张图标，分不开，一律当成普通版。
海克斯图标的原图把形状放在红色通道里，游戏里按品质上色（银、金、彩），所以只比形状。
有些海克斯共用一个图标（例如 新纪元 和 新纪元+），比对结果给出所有可能的 id，再靠三选一时读到的名字分清。
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Callable, Iterable, Mapping

import numpy as np
from PIL import Image

from tft_helper.vod.hud import (
    AUGMENT_AWAY,
    AUGMENT_CENTER,
    AUGMENT_PITCH,
    BENCH_MORE,
    BENCH_PITCH,
    BENCH_SLOTS,
    BENCH_X,
    BENCH_Y0,
    RESULT_ITEM_PITCH,
    Box,
    Frame,
    Hud,
)

CDN = "https://cdn.metatft.com"
ICON_SIZE = 64


@dataclass(frozen=True)
class Look:
    """装备图标在某一处有多大、怎么算认对。"""

    size: int                           # 1080p 画面上的边长
    core: int                           # 只比中间这么大一块（去掉边框）
    score: float
    lead: float
    reach: int = 2                      # 位置允许差几个像素
    sure: tuple[float, float] = (0.0, 0.0)      # 分数、领先都到这么多才算有把握


# 装备栏。实测 3 份录像六千多格：没被压着的 0.73 以上、领先 0.25 以上（装备拆卸器只有 0.65~0.70，比金制的多 0.17）；
# 鼠标、拖着的装备压在空格子上时，会有一眼像某件装备，最高 0.64；真的装备被压着时能低到 0.5
BENCH_ITEM = Look(38, 30, 0.55, 0.06, sure=(0.7, 0.2))
WORN_ITEM = Look(22, 18, 0.65, 0.2)     # 结算页上头像下面的小图标：实测对的 0.72~0.97、领先 0.35 以上，没有装备的位置最高 0.53
MAX_WORN = 3                            # 一个英雄最多带几件
ITEM_EMPTY = 22.0                       # 格子里亮度变化比这小就是空的（实测空格 11~12，有装备 50 以上）
ITEM_SAME = 0.97                        # 两张图标像到这个程度就是同一张图
ITEM_ORDER = ("component", "craftable", "emblem", "artifact", "other", "radiant")
UNKNOWN = ""                            # 格子里有东西，但没认出来
UNSURE = "?"                            # 加在编号前面：像这件，可是没把握
# 图标两两太像（相关系数 0.64 以上）的几种：摆得清清楚楚也常常没把握。别的成装、散件、纹章都没这么像的
ALIKE = re.compile("Duplicator|Remover|Encore|Selector|Pentakill")

AUGMENT_SIZES, AUGMENT_CORE = (42, 44), 34
AUGMENT_REACH = 2
AUGMENT_SCORE = 0.66                    # 实测对的 0.82~0.93，错的最高 0.60
AUGMENT_SAME = 0.03                     # 分数差这么点的是共用图标的几张
AUGMENT_MAX = 5


@dataclass(frozen=True)
class Face:
    """某一处的英雄头像长什么样。"""

    size: int                           # 头像（去掉边框）在 1080p 画面上的边长
    core: tuple[int, int, int, int]     # 只比这一块（左、上、右、下）
    reach: int                          # 位置允许差几个像素
    score: float
    lead: float
    anchor: str = "center"
    rough: float = 0.0                  # 裁出来的一格三个颜色平均起伏（标准差）不到这么多，就是空的


# 结算页：上沿有星星，下沿压着装备。实测对的 0.63~0.94，领先第二像的 0.17~0.47。空格子没有框，透出后面的草地，
# 看着平，也会凑出 0.71 分、领先 0.19，光看分数分不开；颜色的起伏分得开：头像最低 41，空格子最高 17
RESULT_FACE = Face(62, (6, 12, 56, 42), 3, 0.5, 0.1, rough=30.0)
# 每回合打完，右边伤害统计里的小头像：下沿压着星星。实测 2900 多格，对的最低 0.88、领先最少 0.40；光标压着时 0.43。
# 没在显示统计时，平的画面偶尔有 0.81，但只领先 0.11。它在哪一列是照旁边的底色找的，可能差一两个像素
TEAM_FACE = Face(28, (2, 3, 26, 22), 2, 0.75, 0.25, "right")
# MetaTFT 的图取景比游戏里宽的：只用 64×64 图标里的这一块（左、上、边长）
ZOOMED = {"DA_Sett19": (23, 2, 31)}


def bench_name(ident: str, name: Callable[[str], str]) -> str:
    """装备栏里读出来的一格，给人看的名字，没把握的后面加问号。没认出来是空的。"""
    return name(ident.removeprefix(UNSURE)) + ("?" if ident.startswith(UNSURE) else "") if ident else ""


# ---- 图标文件 ----------------------------------------------------------------


def icon_urls(kind: str, ident: str) -> list[str]:
    original = f"{CDN}/file/metatft/{kind}/{ident.lower()}.png"
    return [f"{CDN}/cdn-cgi/image/width={ICON_SIZE},height={ICON_SIZE},format=png/{original}", original]


def http_fetch(timeout: float = 15.0) -> Callable[[str], bytes]:
    import httpx

    from tft_helper import __version__

    local = threading.local()

    def fetch(url: str) -> bytes:
        client = getattr(local, "client", None)
        if client is None:
            client = local.client = httpx.Client(headers={"User-Agent": f"tft-helper-prototype/{__version__}"},
                                                 timeout=timeout, follow_redirects=True)
        resp = client.get(url)
        if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
            raise OSError(f"HTTP {resp.status_code}")
        return resp.content

    return fetch


class IconFiles:
    """按 kind（items / augments / champions）和 id 取图标（RGBA 数组）。取不到的就没有，不报错。"""

    def __init__(self, directory: Path, fetch: Callable[[str], bytes] | None = None, workers: int = 8) -> None:
        self.directory = directory
        self._fetch = fetch
        self._workers = workers

    def load(self, kind: str, idents: Iterable[str]) -> dict[str, np.ndarray]:
        idents = list(idents)
        with ThreadPoolExecutor(self._workers) as pool:
            images = list(pool.map(lambda i: self._one(kind, i), idents))
        return {i: im for i, im in zip(idents, images) if im is not None}

    def file(self, kind: str, ident: str) -> Path:
        return self.directory / kind / f"{ident.lower()}.png"

    def png(self, kind: str, ident: str) -> bytes | None:
        """原图的字节（网页里用）。没有就先下载；还是没有时 None。"""
        if not self.file(kind, ident).is_file():
            self._one(kind, ident)
        try:
            return self.file(kind, ident).read_bytes()
        except OSError:
            return None

    def _one(self, kind: str, ident: str) -> np.ndarray | None:
        path = self.file(kind, ident)
        try:
            return _decode(path.read_bytes())
        except (OSError, ValueError):
            pass
        for url in icon_urls(kind, ident) if self._fetch else ():
            try:
                data = self._fetch(url)
                image = _decode(data)
            except Exception:  # noqa: BLE001 — 连不上、404、不是图片：换下一个地址
                continue
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
            except OSError:
                pass
            return image
        return None


def _decode(data: bytes) -> np.ndarray:
    with Image.open(BytesIO(data)) as im:
        return np.asarray(im.convert("RGBA").resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS))


# ---- 比对 --------------------------------------------------------------------


def _unit(rows: np.ndarray) -> np.ndarray:
    """每行（一张图）减去平均、长度变成 1：两行相乘就是相关系数。"""
    rows = rows - rows.mean(axis=1, keepdims=True)
    return rows / (np.linalg.norm(rows, axis=1, keepdims=True) + 1e-6)


def _core(image: np.ndarray, size: int, core: int) -> np.ndarray:
    import cv2

    small = cv2.resize(image.astype(np.float32), (size, size), interpolation=cv2.INTER_AREA)
    at = (size - core) // 2
    return small[at:at + core, at:at + core]


def _windows(area: np.ndarray, core: int, reach: int) -> np.ndarray:
    """area 正中间那块，以及上下左右各挪几个像素的，摊平成一行一块。"""
    h, w = area.shape[:2]
    top, left = (h - core) // 2, (w - core) // 2
    rows = [area[top + dy:top + dy + core, left + dx:left + dx + core].reshape(-1)
            for dy in range(-reach, reach + 1) for dx in range(-reach, reach + 1)]
    return np.asarray(rows, dtype=np.float32)


def _slide(area: np.ndarray, core: tuple[int, int, int, int], reach: int) -> np.ndarray:
    """core（左、上、右、下）那一块，以及往右、往下各挪 1 到 2×reach 个像素的每一块，各摊成一行（和 _flat_rgb 一样处理过）。
    先往右挪，再往下挪，所以正中间那行是不偏的。"""
    x0, y0, x1, y1 = core
    part = area[y0:y1 + 2 * reach, x0:x1 + 2 * reach].astype(np.float32)
    blocks = np.lib.stride_tricks.sliding_window_view(part, (y1 - y0, x1 - x0), axis=(0, 1))      # 行、列、通道、高、宽
    blocks = blocks - blocks.mean(axis=(3, 4), keepdims=True)
    rows = blocks.transpose(0, 1, 3, 4, 2).reshape(blocks.shape[0] * blocks.shape[1], -1)
    return rows / (np.linalg.norm(rows, axis=1, keepdims=True) + 1e-6)


def _peak(scores: np.ndarray, reach: int, slip: tuple[float, float]) -> tuple[float, float] | None:
    """scores 是 _slide() 每一行的分数：最高的那处离正中多远（右、下），看旁边两格估到零点几个像素。在最边上的不算。
    slip 是裁的时候取整多挪的那一点。"""
    grid = scores.reshape(2 * reach + 1, 2 * reach + 1)
    y, x = np.unravel_index(int(grid.argmax()), grid.shape)
    if not (0 < x < 2 * reach and 0 < y < 2 * reach):
        return None

    def between(before: float, top: float, after: float) -> float:
        bend = before - 2 * top + after
        return float((before - after) / (2 * bend)) if bend < 0 else 0.0

    return (x - reach + between(grid[y, x - 1], grid[y, x], grid[y, x + 1]) + slip[0],
            y - reach + between(grid[y - 1, x], grid[y, x], grid[y + 1, x]) + slip[1])


def item_order(kinds: Mapping[str, str]) -> list[str]:
    """装备 id 按常见程度排（kinds：id → 种类）。图标一样的几件，ItemIcons 只认排在最前面的那件。"""
    return sorted(kinds, key=lambda i: (ITEM_ORDER.index(kinds[i]) if kinds[i] in ITEM_ORDER else len(ITEM_ORDER), i))


class ItemIcons:
    """画面上某一处的装备图标（装备栏的、结算页上英雄带着的）。"""

    def __init__(self, icons: Mapping[str, np.ndarray], look: Look = BENCH_ITEM) -> None:
        self.look = look
        self.ids: list[str] = []
        rows: list[np.ndarray] = []
        for ident, picture in icons.items():
            icon = picture.astype(np.float32)
            row = _flat_rgb(_core(icon[..., :3] * (icon[..., 3:] / 255), look.size, look.core))
            if not rows or float((np.stack(rows) @ row).max()) < ITEM_SAME:
                self.ids.append(ident)
                rows.append(row)
        self._bank = np.stack(rows) if rows else np.zeros((0, 1), np.float32)

    def read(self, hud: Hud, frame: Frame) -> tuple[str, ...]:
        """装备栏从上到下的装备 id，没认出来的格子是 UNKNOWN，没把握的前面加 UNSURE。超过 10 件时接着看右边那一列。

        装备从上往下连续放，但拖走、用掉一件以后，那一格会空一两秒，下面的才补上来：所以遇到空格还要往下看。
        空格下面认不出来的不算（那里多半本来就没有东西）。

        右边那一列开没开看边框，窗口小的时候边框太细，看不清：左边满了、右边第一格又清清楚楚是一件装备，也算开着。"""
        items: list[str] = []
        gap = False
        for k in range(BENCH_SLOTS * 2):
            right, down = divmod(k, BENCH_SLOTS)
            area = self._area(hud, frame, BENCH_X + right * BENCH_MORE, BENCH_Y0 + down * BENCH_PITCH, "left")
            empty = float(area.std()) < ITEM_EMPTY
            found = None if empty else self.match(area)
            if k == BENCH_SLOTS and not hud.two_columns(frame) and (gap or not found or not found[1]):
                break
            if empty:
                gap = True
            elif found or not gap:
                items.append(UNKNOWN if not found else found[0] if found[1] else UNSURE + found[0])
        return tuple(items)

    def worn(self, hud: Hud, frame: Frame, cx: float, cy: float) -> tuple[str, ...]:
        """头像下面居中排的几件，正中在 (cx, cy)。有几件，位置就不同：每种件数都试，取认出来最多的；一样多时取件数少的。"""
        best: tuple[str, ...] = ()
        for count in range(1, MAX_WORN + 1):
            found = [self.match(self._area(hud, frame, cx + (k - (count - 1) / 2) * RESULT_ITEM_PITCH, cy)) for k in range(count)]
            items = tuple(hit[0] for hit in found if hit)
            if len(items) > len(best):
                best = items
        return best

    def _area(self, hud: Hud, frame: Frame, cx: float, cy: float, anchor: str = "center") -> np.ndarray:
        half = self.look.core / 2 + self.look.reach + 1
        return hud.crop(frame, Box(cx - half, cy - half, cx + half, cy + half, anchor))

    def match(self, area: np.ndarray) -> tuple[str, bool] | None:
        """(最像哪件, 有没有把握)。哪件都不像是 None。"""
        found = self._best(area, self.look.reach)
        if found is None:
            return None
        who, sure, _ = found
        return self.ids[who], sure

    def find(self, hud: Hud, frame: Frame, cx: float, cy: float, reach: int, anchor: str = "center") -> tuple[float, float] | None:
        """(cx, cy) 周围 reach 个像素以内有没有一件有把握的装备：有的话，它的正中往右、往下偏了多少。"""
        if float(self._area(hud, frame, cx, cy, anchor).std()) < ITEM_EMPTY:
            return None
        half = self.look.core / 2 + reach
        box = Box(cx - half, cy - half, cx + half, cy + half, anchor)
        found = self._best(hud.crop(frame, box), reach)
        return _peak(found[2], reach, hud.slip(frame, box)) if found and found[1] else None

    def _best(self, area: np.ndarray, reach: int) -> tuple[int, bool, np.ndarray] | None:
        """(最像第几件, 有没有把握, 每挪一处的分数)。"""
        h, w = area.shape[:2]
        core = self.look.core
        left, top = (w - core) // 2 - reach, (h - core) // 2 - reach
        every = _slide(area, (left, top, left + core, top + core), reach) @ self._bank.T
        scores = every.max(axis=0)
        order = np.argsort(-scores)
        best = float(scores[order[0]])
        lead = best - float(scores[order[1]]) if len(order) > 1 else 1.0
        if best < self.look.score or lead < self.look.lead:
            return None
        return int(order[0]), best >= self.look.sure[0] and lead >= self.look.sure[1], every[:, order[0]]


def _flat_rgb(image: np.ndarray) -> np.ndarray:
    """每个通道各自减平均再摊平、归一化：整体偏亮偏暗不影响。"""
    image = image - image.mean(axis=(0, 1), keepdims=True)
    row = image.reshape(-1)
    return row / (float(np.linalg.norm(row)) + 1e-6)


class AugmentIcons:
    def __init__(self, icons: Mapping[str, np.ndarray]) -> None:
        self.ids = sorted(icons)
        rows = {size: [] for size in AUGMENT_SIZES}
        for ident in self.ids:
            icon = icons[ident].astype(np.float32)
            shape = icon[..., 0] * (icon[..., 3] / 255)
            for size in AUGMENT_SIZES:
                rows[size].append(_core(shape, size, AUGMENT_CORE).reshape(-1))
        self._banks = [_unit(np.asarray(r, dtype=np.float32)) for r in rows.values() if r]

    def read(self, hud: Hud, frame: Frame) -> tuple[tuple[str, ...], ...]:
        """自己已选的海克斯，从左到右；每个是一组可能的 id（共用图标的分不开），没认出来的那个是空的。

        图标一直居中排，有几个，位置就不同：每种个数都试，取认出来最多的；一样多时取个数少的。
        在自己棋盘和在别人棋盘时，正中的位置差一点，两处都试。"""
        if not self._banks:
            return ()
        cy = AUGMENT_CENTER[1]
        half = AUGMENT_CORE / 2 + AUGMENT_REACH + 1
        best: tuple[tuple[str, ...], ...] = ()
        hits = 0
        for cx in (AUGMENT_CENTER[0], AUGMENT_CENTER[0] + AUGMENT_AWAY):
            for count in range(1, AUGMENT_MAX + 1):
                xs = [cx + (k - (count - 1) / 2) * AUGMENT_PITCH for k in range(count)]
                found = tuple(self.match(hud.crop(frame, Box(x - half, cy - half, x + half, cy + half))) for x in xs)
                if sum(map(bool, found)) > hits:
                    best, hits = found, sum(map(bool, found))
        return best

    def match(self, area: np.ndarray) -> tuple[str, ...]:
        queries = _unit(_windows(area.max(axis=2).astype(np.float32), AUGMENT_CORE, AUGMENT_REACH))
        scores = np.max([(queries @ bank.T).max(axis=0) for bank in self._banks], axis=0)
        best = float(scores.max())
        if best < AUGMENT_SCORE:
            return ()
        # 按 id 排，不按分数：图标一样的几个，分数谁高谁低每帧都不同
        return tuple(self.ids[int(i)] for i in np.flatnonzero(scores >= best - AUGMENT_SAME))


class UnitIcons:
    """画面上某一处的英雄头像（结算页的、伤害统计里的）。"""

    def __init__(self, icons: Mapping[str, np.ndarray], face: Face = RESULT_FACE) -> None:
        import cv2

        self.face = face
        x0, y0, x1, y1 = face.core
        self.ids = sorted(icons)
        rows = []
        for ident in self.ids:
            icon = icons[ident].astype(np.float32)
            if ident in ZOOMED:
                left, top, side = ZOOMED[ident]
                icon = icon[top:top + side, left:left + side]
            picture = cv2.resize(icon[..., :3] * (icon[..., 3:] / 255), (face.size, face.size), interpolation=cv2.INTER_AREA)
            rows.append(_flat_rgb(picture[y0:y1, x0:x1]))
        self._bank = np.stack(rows) if rows else np.zeros((0, 1), np.float32)
        self._same = self._bank @ self._bank.T >= ITEM_SAME       # 几个英雄共用一张头像时，不算分不清

    def match(self, hud: Hud, frame: Frame, cx: float, cy: float) -> str | None:
        """中心在 (cx, cy) 的头像是谁。"""
        found = self._best(hud, frame, cx, cy, self.face.reach)
        return self.ids[int(np.flatnonzero(self._same[found[0]])[0])] if found else None

    def score(self, hud: Hud, frame: Frame, spots: Iterable[tuple[float, float]]) -> float:
        """这几处的头像认得有多准：认出来的几个英雄，分数加起来。比较画面怎么摆才对时用。

        同一个英雄只算一次：平的画面上有一道边，每处都会像同一张头像。"""
        best: dict[int, float] = {}
        for cx, cy in spots:
            found = self._best(hud, frame, cx, cy, self.face.reach)
            if found:
                best[found[0]] = max(best.get(found[0], 0.0), float(found[1].max()))
        return sum(best.values())

    def find(self, hud: Hud, frame: Frame, cx: float, cy: float, reach: int) -> tuple[float, float] | None:
        """(cx, cy) 周围 reach 个像素以内有没有认得出的头像：有的话，它的中心往右、往下偏了多少。"""
        found = self._best(hud, frame, cx, cy, reach)
        return _peak(found[1], reach, hud.slip(frame, self._box(cx, cy, reach))) if found else None

    def drawn(self, hud: Hud, frame: Frame, cx: float, cy: float) -> bool:
        """这一格画着东西，不是空的。"""
        return self._rough(hud.crop(frame, self._box(cx, cy, self.face.reach)))

    def _rough(self, area: np.ndarray) -> bool:
        return not self.face.rough or float(area.std(axis=(0, 1)).mean()) >= self.face.rough

    def _box(self, cx: float, cy: float, reach: int) -> Box:
        half = self.face.size / 2 + reach
        return Box(cx - half, cy - half, cx + half, cy + half, self.face.anchor)

    def _best(self, hud: Hud, frame: Frame, cx: float, cy: float, reach: int) -> tuple[int, np.ndarray] | None:
        """(最像第几个, 每挪一处的分数)。"""
        area = hud.crop(frame, self._box(cx, cy, reach))
        if not self.ids or not self._rough(area):
            return None
        every = _slide(area, self.face.core, reach) @ self._bank.T
        scores = every.max(axis=0)
        top = int(scores.argmax())
        others = scores[~self._same[top]]
        if scores[top] < self.face.score or (len(others) and scores[top] - others.max() < self.face.lead):
            return None
        return top, every[:, top]
