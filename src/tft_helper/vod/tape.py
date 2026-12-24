"""一个录像的读数；同一场直播切成几个文件时，把换文件时打到一半的那一局接起来。

直播回放常常一小时存一个文件，文件和文件之间还会少几十秒。每个文件照样分开认、分开存读数，拼回合的时候再看：
后一个文件的开头是不是前一个没打完的那一局。是的话把那半局挪到前一个后面，不用重新认。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path
from typing import Any, Generator, Sequence

from tft_helper.vod.game import at, game_over, position, spans, split_rounds
from tft_helper.vod.hud import Frame
from tft_helper.vod.reader import Reading
from tft_helper.vod.video import Video

SEAM = 1.0                    # 接的地方隔开几秒（真正少了多久不知道）
MOST_MISSED = 4               # 换文件时最多少几个回合：再多就当成别的局


@dataclass
class Tape:
    path: Path
    readings: list[Reading]
    meta: dict[str, Any]
    mark: str = ""                                                    # 命令行里打的“[第几个/一共几个]”
    more: list[tuple[float, Path]] = field(default_factory=list)      # 后面接了哪些文件：(从第几秒起, 文件)

    @property
    def end(self) -> float:
        return float(self.meta["end"])

    @property
    def paths(self) -> list[Path]:
        return [self.path, *(path for _, path in self.more)]

    def at(self, times: Sequence[float]) -> Generator[Frame, None, None]:
        """那几个时刻的画面，在哪个文件里就从哪个文件取。"""
        parts = [(0.0, self.path), *self.more]
        where = lambda t: max(k for k, (start, _) in enumerate(parts) if start <= max(t, 0.0))  # noqa: E731
        for k, group in groupby(times, key=where):
            start, path = parts[k]
            wanted = {t - start: t for t in group}
            for frame in Video(path).at(wanted):
                yield Frame(frame.image, wanted[frame.t])


@dataclass(frozen=True)
class _Edge:
    """文件结尾（开头）那一局当时的样子。"""

    stage: str
    level: int | None
    health: int | None
    augments: tuple[frozenset[str], ...]        # 已选的海克斯，每个是图标对得上的几种

    def carries_on(self, after: _Edge) -> bool:
        """after 是不是同一局接着打。海克斯有三百多种，都对得上就是，一个都对不上就不是。

        还没选海克斯、只看清一部分的，再看等级和血量：等级只能升，血量只能掉。"""
        if not 0 <= position(after.stage) - position(self.stage) <= MOST_MISSED:
            return False
        if self.augments and after.augments:
            same = sum(any(one & other for other in after.augments) for one in self.augments)
            if same in (0, len(self.augments)):
                return same > 0
        return (None not in (self.level, after.level, self.health, after.health)
                and self.level <= after.level <= self.level + 2 and after.health <= self.health)


def _edge(readings: Sequence[Reading], end: float, *, first: bool) -> tuple[_Edge | None, float]:
    """(开头或者结尾那一局的样子, 开头那一局到什么时候为止)。没有回合，或者结尾那一局打完了，是 None。"""
    games = split_rounds(readings, end)
    if not games:
        return None, math.inf
    timeline = games[0 if first else -1]
    stop = games[1][0].t0 if first and len(games) > 1 else math.inf
    part = [r for r in readings if timeline[0].t0 - 1 <= r.t < stop]
    if not first and game_over(part) is not None:
        return None, math.inf

    def seen(kind: str) -> Any:
        found = [s for s in spans(part, kind, end) if s.value]
        return (found[0].value if first else at(found, end)) if found else None

    owned = [[frozenset(ids) for ids in r.value if ids] for r in part if r.kind == "augments"]
    health = seen("health")
    return _Edge(timeline[0 if first else -1].value, seen("level"), health[0] if health else None,
                 tuple(max(owned, key=len, default=()))), stop


def join(a: Tape, b: Tape) -> bool:
    """b 的开头是 a 结尾没打完的那一局时，把那半局从 b 挪到 a 的后面。"""
    before, _ = _edge(a.readings, a.end, first=False)
    after, stop = _edge(b.readings, b.end, first=True)
    if not before or not after or not before.carries_on(after):
        return False
    start = a.end + SEAM
    mine = [r for r in b.readings if r.t < stop]
    choice = next((r.value for r in reversed(a.readings) if r.kind == "choice"), None)
    a.readings = [*a.readings, *([Reading(a.end, "choice", None)] if choice else []),        # 选到一半换的文件
                  Reading(a.end, "bar", False), Reading(a.end, "seam", None),
                  *(Reading(round(r.t + start, 2), r.kind, r.value) for r in mine)]
    a.meta = {**a.meta, "end": round(start + min(stop, b.end), 2)}
    a.more.append((start, b.path))
    b.readings = b.readings[len(mine):]
    return True
