"""一个录像的读数；同一场直播切成几个文件时，把换文件时打到一半的那一局接起来。

直播回放常常一小时存一个文件，文件和文件之间还会少几十秒。每个文件照样分开认、分开存读数，拼回合的时候再看：
后一个文件的开头是不是前一个没打完的那一局。是的话把那半局挪到前一个后面，不用重新认。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path
from typing import Any, Callable, Generator, Sequence

from tft_helper.vod.game import at, game_over, levels, owned_augments, position, spans, split_rounds
from tft_helper.vod.hud import Frame
from tft_helper.vod.reader import Reading
from tft_helper.vod.video import Video

READINGS = ".readings.jsonl"
RECORD = ".metatft.json"      # 一局一个文件的录像，旁边放着 MetaTFT 对这一局的记录（truth.py）
SEAM = 1.0                    # 接的地方隔开几秒（真正少了多久不知道）
MOST_MISSED = 4               # 换文件时最多少几个回合：再多就当成别的局
SHORT = 16                    # 录像的名字多宽就不用缩了（一个汉字算两格）


def recorded(path: Path) -> str:
    """文件名里写的是哪天（年-月-日），没写是空。"""
    found = re.search(r"(?<!\d)(20\d\d)-?([01]\d)-?([0-3]\d)(?!\d)", path.name)
    return "-".join(found.groups()) if found else ""


def who(path: Path) -> str:
    """谁的录像：放录像的文件夹叫什么，最后带着日期的（“某某-1220”）去掉日期。"""
    name = path.resolve().parent.name
    short = re.sub(r"[ _-]+(?:20\d\d[._-]?)?[01]\d[._-]?[0-3]\d$", "", name)
    return short if re.search(r"[^\d ._-]", short) else name         # 文件夹就叫一个日期的，不去


def stem_of(path: Path) -> str:
    return path.name[:-len(READINGS)] if path.name.endswith(READINGS) else path.stem


def record_of(path: Path) -> Path:
    return path.with_name(f"{stem_of(path)}{RECORD}")


def short_names(names: Sequence[str]) -> list[str]:
    """汇总里每个录像怎么叫。直播回放的名字很长又都差不多，每局都写一遍的话汇总里就全是标题了，所以长的只留分得清谁是谁的那几个词：
    “2026-12-20 直播回放 [BV1xx411c7mD] P01”和“… P02” → “2026-12-20 P01”“2026-12-20 P02”。

    同一类的词要去掉就一起去掉，够短了就停。"""
    split = [name.split() for name in names]
    size: dict[tuple[int, str], int] = {}
    for words in split:
        for kind in set(map(_kind, words)):
            size[kind] = max(size.get(kind, 0), sum(_width(word) for word in words if _kind(word) == kind))
    for gone in sorted(size, key=lambda kind: (kind[0], -size[kind], kind)):
        if all(_width(" ".join(words)) <= SHORT for words in split):
            break
        rest = [[word for word in words if _kind(word) != gone] for words in split]
        if len(set(map(tuple, rest))) == len(set(names)) > 1 and all(rest):
            split = rest
    return [" ".join(words) for words in split]


def _kind(word: str) -> tuple[int, str]:
    """(第几个去掉, 哪一类)：先去一长串的编号，再去标题里的字，日期和第几 P 最后。"""
    if re.fullmatch(r"\[?(?=\w*[0-9])(?=\w*[A-Za-z])[0-9A-Za-z_]{8,}\]?", word):
        return 0, "编号"
    if re.fullmatch(r"[0-9.:_-]+", word):
        return 2, "日期"
    if re.fullmatch(r"[Pp][0-9]+", word):
        return 3, "第几 P"
    return 1, re.sub(r"[0-9A-Za-z]+", "x", word) if re.search(r"[0-9A-Za-z]", word) else "字"


def _width(text: str) -> int:
    return sum(1 if c.isascii() else 2 for c in text)


@dataclass
class Tape:
    path: Path
    readings: list[Reading]
    meta: dict[str, Any]
    mark: str = ""                                                      # 命令行里打的“[第几个/一共几个]”
    name: str = ""                                                      # 汇总里怎么叫它，不给就是文件名
    more: list[tuple[float, Tape]] = field(default_factory=list)        # 后面接了哪些：(从第几秒起, 录像)

    def __post_init__(self) -> None:
        self.name = self.name or stem_of(self.path)

    @property
    def end(self) -> float:
        return float(self.meta["end"])

    @property
    def paths(self) -> list[Path]:
        return [self.path, *(tape.path for _, tape in self.more)]

    def titles(self, count: int, name: Callable[[Tape], str] = lambda tape: tape.name) -> list[str]:
        """里面 count 局各叫什么。最后一局打到一半换了文件的，写明后面在哪个里。"""
        out = [name(self) + ("" if count == 1 else f" 第 {i} 局") for i in range(1, count + 1)]
        if out and self.more:
            out[-1] += f"（后面在 {'、'.join(name(tape) for _, tape in self.more)}）"
        return out

    def at(self, times: Sequence[float]) -> Generator[Frame, None, None]:
        """那几个时刻的画面，在哪个文件里就从哪个文件取。"""
        parts = [(0.0, self.path), *((start, tape.path) for start, tape in self.more)]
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
                and self.level <= after.level and after.health <= self.health)


def _edge(readings: Sequence[Reading], end: float, *, first: bool) -> tuple[_Edge | None, float]:
    """(开头或者结尾那一局的样子, 开头那一局到什么时候为止)。没有回合，或者结尾那一局打完了，是 None。"""
    games = split_rounds(readings, end)
    if not games:
        return None, math.inf
    timeline = games[0 if first else -1]
    stop = games[1][0].t0 if first and len(games) > 1 else math.inf
    part = [r for r in readings if timeline[0].t0 - 1 <= r.t < stop]
    if not first and game_over(part, timeline[-1].t0, end) is not None:
        return None, math.inf

    def seen(kind: str) -> Any:
        found = levels(part, end) if kind == "level" else [s for s in spans(part, kind, end) if s.value]
        return (found[0].value if first else at(found, end)) if found else None

    owned = [[frozenset(ids) for ids in s.value if ids] for s in owned_augments(part, end)]
    health = seen("health")
    return _Edge(timeline[0 if first else -1].value, seen("level"), health[0] if health else None,
                 tuple(max(owned, key=len, default=()))), stop


def join(a: Tape, b: Tape) -> bool:
    """b 的开头是 a 结尾没打完的那一局时，把那半局从 b 挪到 a 的后面。不在一个文件夹里的不是同一场；
    有记录的是一局一个文件，结尾带着下一局的开头也不接。"""
    if a.path.parent != b.path.parent or any(record_of(tape.path).is_file() for tape in (a, b)):
        return False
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
    a.more.append((start, b))
    b.readings = b.readings[len(mine):]
    return True
