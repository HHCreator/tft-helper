"""和 MetaTFT 的记录比：录像旁边有同名的 .metatft.json 时，名次、等级、最后的棋盘自动核对，不用一帧帧看画面。

一局一个文件的录像才有这份记录，只写选手自己的：
{"place": 3, "level": 9, "last_round": "6-2", "units": [{"id": …, "stars": 2, "items": […]}], "augments": […]}，不知道的是 null。
认的时候不看它，认完才拿来对，所以对得上几成就是真的准确率。对完以后，第几名、最后谁带什么照记录写。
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
from tft_helper.vod.tape import record_of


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
        found = json.loads(record_of(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _board(truth: Mapping[str, Any], snap: Snapshot) -> dict[str, tuple[int, tuple[str, ...]]]:
    """最后的棋盘：英雄 → (几星，没写是 0, 带着什么)。召唤出来的不算；上了两个同名的并成一个。"""
    out: dict[str, tuple[int, tuple[str, ...]]] = {}
    for unit in truth.get("units") or []:
        if unit.get("id") in snap.units:
            stars, items = out.get(unit["id"], (0, ()))
            out[unit["id"]] = max(stars, unit.get("stars") or 0), (*items, *(unit.get("items") or ()))
    return out


def _plain(items: Iterable[str]) -> list[str]:
    """光明版的图标和普通的一样，画面上分不开，都算普通的。"""
    return [re.sub(r"_?Radiant$", "", item) for item in items]


def compare(games: Sequence[Game], truth: Mapping[str, Any], snap: Snapshot) -> tuple[Game, tuple[Check, ...]]:
    """(记录说的是哪一局, 每样东西对上几个)。文件里别的局是开局前在看回放、打完又开了下一局，所以是打得最久的那局。"""
    game, out = max(games, key=lambda g: g.t1 - g.t0), []

    def one(name: str, mine: Any, real: Any) -> None:
        if real is not None:
            out.append(Check(name, int(mine == real), 1, "" if mine == real else f"{'没看到' if mine is None else f'认成 {mine}'}，其实是 {real}"))

    def many(name: str, mine: Iterable[str], real: Iterable[str], called: Callable[[str], str] = snap.name) -> None:
        mine, real = Counter(mine), Counter(real)
        if real:
            said = [f"{word} {'、'.join(map(called, rest.elements()))}" for word, rest in (("漏", real - mine), ("多", mine - real)) if rest]
            out.append(Check(name, (mine & real).total(), real.total(), "，".join(said)))

    last, units = next((r for r in reversed(game.rounds) if r.board), None), _board(truth, snap)
    one("名次", game.place, truth.get("place"))
    one("等级", game.rounds[-1].level, truth.get("level"))
    one("最后一回合", game.rounds[-1].stage, truth.get("last_round"))
    many("英雄", last.board.units if last else (), list(units), snap.short_name)
    both = [(u, last.stars.get(u, 1), stars) for u, (stars, _) in units.items() if last and u in last.board.units and stars]
    if both:
        out.append(Check("星级", sum(a == b for _, a, b in both), len(both),
                         "，".join(f"{snap.short_name(u)} 认成 {a} 星，其实 {b} 星" for u, a, b in both if a != b)))
    if game.final_items:           # 结算页看清了才比
        many("装备", _plain(game.final_items), _plain(i for _, items in units.values() for i in items))
    many("海克斯", game.augments, truth.get("augments") or [])
    return game, tuple(out)


def fill(game: Game, truth: Mapping[str, Any], snap: Snapshot) -> None:
    """比完以后，第几名、最后谁带什么照记录写：结算页常常一闪就关了，画面上不一定看得清。"""
    if truth.get("place"):
        game.place, game.over = truth["place"], True
    units = _board(truth, snap)
    if any(items for _, items in units.values()):
        game.final = tuple(sorted(units, key=lambda u: (-len(units[u][1]), -snap.unit_cost(u), u)))
        game.final_stars = {u: stars for u, (stars, _) in units.items() if stars}
        game.final_worn = {u: items for u, (_, items) in units.items()}
        game.final_items = tuple(_plain(i for u in game.final for i in units[u][1]))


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
