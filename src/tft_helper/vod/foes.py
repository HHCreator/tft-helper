"""看过谁的棋盘（读数 foe）：点开别人看一眼，羁绊栏就换成他的。

每个人只留最后一次看到的。只分得出是不是同一个人（头像、名字的样子对得上），不知道是谁：名字写的是什么，从头到尾不认、不记。
他多半在走哪条路、会用到谁，是 dev/rivals.py 的事。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from tft_helper.vod.board import TraitCount, TraitPanel
from tft_helper.vod.reader import Reading


@dataclass(frozen=True)
class Foe:
    """看到的一个别人的棋盘。"""

    who: int                 # 这一局里第几个看到的人
    stage: str               # 哪回合看的
    panel: TraitPanel


def panel_of(value: dict[str, Any]) -> TraitPanel:
    """读数里的羁绊栏 → TraitPanel。"""
    rows = tuple(TraitCount(trait, count, active) for trait, count, active in value["rows"])
    return TraitPanel(rows, value.get("hidden", 0), value.get("missing", 0))


def foes(readings: Iterable[Reading]) -> tuple[Foe, ...]:
    """这一局（readings 只是这一局的）看过哪几个人，最近看的在前。"""
    stage, seen = "", {}
    for r in readings:
        if r.kind == "stage":
            stage = r.value
        elif r.kind == "foe":
            seen.pop(r.value["who"], None)
            seen[r.value["who"]] = Foe(r.value["who"], stage, panel_of(r.value))
    return tuple(reversed(seen.values()))
