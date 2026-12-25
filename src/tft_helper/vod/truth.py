"""和 MetaTFT 的记录比：录像旁边有同名的 .metatft.json 时，名次、等级、最后的棋盘自动核对，不用一帧帧看画面。

一局一个文件的录像才有这份记录，只写选手自己的：
{"place": 3, "level": 9, "last_round": "6-2", "units": [{"id": …, "stars": 2, "items": […]}], "augments": […]}，不知道的是 null。
认的时候不看它，认完才拿来对，所以对得上几成就是真的准确率。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import Game
from tft_helper.vod.tape import stem_of

TRUTH = ".metatft.json"


@dataclass(frozen=True)
class Check:
    """一样东西对上几个，不对的写出来。"""

    name: str
    right: int
    total: int
    wrong: str = ""


def load(path: Path) -> dict[str, Any] | None:
    """录像（或者它的读数）旁边的那份记录，没有是 None。"""
    try:
        found = json.loads((path.parent / f"{stem_of(path)}{TRUTH}").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def compare(games: Sequence[Game], truth: Mapping[str, Any], snap: Snapshot) -> tuple[int, tuple[Check, ...]]:
    """(记录说的是第几局, 每样东西对上几个)。文件里要是还带着下一局的开头，记录说的是打得最久的那局。"""
    k = max(range(len(games)), key=lambda i: games[i].t1 - games[i].t0)
    game, out = games[k], []

    def one(name: str, mine: Any, real: Any) -> None:
        if real is not None:
            out.append(Check(name, int(mine == real), 1, "" if mine == real else f"{'没看到' if mine is None else f'认成 {mine}'}，其实是 {real}"))

    def many(name: str, mine: Iterable[str], real: Iterable[str], called: Callable[[str], str] = snap.name) -> None:
        mine, real = Counter(mine), Counter(real)
        if real:
            said = [f"{word} {'、'.join(map(called, rest.elements()))}" for word, rest in (("漏", real - mine), ("多", mine - real)) if rest]
            out.append(Check(name, (mine & real).total(), real.total(), "，".join(said)))

    last = next((r for r in reversed(game.rounds) if r.board), None)
    units = {u["id"]: u for u in truth.get("units") or [] if u.get("id") in snap.units}        # 召唤出来的不算；上了两个同名的算一个
    one("名次", game.place, truth.get("place"))
    one("等级", game.rounds[-1].level, truth.get("level"))
    one("最后一回合", game.rounds[-1].stage, truth.get("last_round"))
    many("英雄", last.board.units if last else (), list(units), snap.short_name)
    both = [(u, last.stars.get(u, 1), units[u]["stars"]) for u in units if last and u in last.board.units and units[u].get("stars")]
    if both:
        out.append(Check("星级", sum(a == b for _, a, b in both), len(both),
                         "，".join(f"{snap.short_name(u)} 认成 {a} 星，其实 {b} 星" for u, a, b in both if a != b)))
    if game.final_items:           # 结算页看清了才比。光明版的图标和普通的一样，不分
        plain = lambda items: [re.sub(r"_?Radiant$", "", i) for i in items]  # noqa: E731
        many("装备", plain(game.final_items), plain(i for u in units.values() for i in u.get("items") or []))
    many("海克斯", game.augments, truth.get("augments") or [])
    return k, tuple(out)


def text(checks: Sequence[Check]) -> str:
    """一局一行：都对的只写个数，不对的写清楚。"""
    wrong = "；".join(f"{c.name} {c.wrong}" for c in checks if c.wrong)
    return " ".join(f"{c.name} {c.right}/{c.total}" for c in checks) + (f"｜{wrong}" if wrong else "")


def total(found: Sequence[Sequence[Check]]) -> str:
    """很多局合起来：每样东西对上几成。"""
    right: Counter[str] = Counter()
    count: Counter[str] = Counter()
    for check in (c for checks in found for c in checks):
        right[check.name] += check.right
        count[check.name] += check.total
    return "，".join(f"{name} {right[name]}/{n}" for name, n in count.items())
