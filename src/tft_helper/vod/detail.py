"""一个回合的流水账：按先后写升级、每次商店里有谁和买了谁、装备、海克斯，最后是打完时的棋盘。

看他为什么在这一回合变阵时用。一回合十来行，不用打开整局的 JSON。
"""

from __future__ import annotations

from typing import Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import Game, Round, at, shop_events, spans
from tft_helper.vod.reader import Reading
from tft_helper.vod.report import clock

SOON = 0.6                    # 同时发生的几件事，读出来可能差这么多秒


def story(game: Game, stage: str, readings: Sequence[Reading], snap: Snapshot) -> str:
    r = next((r for r in game.rounds if r.stage == stage), None)
    if r is None:
        return f"{stage}：没有这一回合"
    mine = [x for x in readings if game.t0 - 1 <= x.t < game.t1]
    events = [*_levels(r, mine, game.t1), *_picks(game, r, snap), *_items(r, snap), *_shops(game, r, mine, snap)]
    money = "" if r.gold_start is None else f"{r.gold_start} 金"
    head = f"{stage}（{clock(r.t0)} 起 {round(r.t1 - r.t0)} 秒）" + " ".join(
        x for x in (f"{r.level} 级" if r.level else "", money, f"{r.health} 血" if r.health is not None else "") if x)
    lines = [f"  +{max(0, round(t - r.t0))} 秒 {what}" for t, what in sorted(events, key=lambda e: e[0])]
    return "\n".join([head, *lines, *_board(r, snap)])


def _levels(r: Round, readings: Sequence[Reading], end: float) -> list[tuple[float, str]]:
    found = spans(readings, "level", end)
    return [(now.t0, f"升 {now.value}") for before, now in zip(found, found[1:]) if r.t0 <= now.t0 < r.t1 and now.value > before.value]


def _picks(game: Game, r: Round, snap: Snapshot) -> list[tuple[float, str]]:
    out = []
    for p in game.picks:
        if p.stage != r.stage:
            continue
        said = " / ".join(snap.name(i) for i in p.last) + (f"，换过 {p.rerolls} 次" if p.rerolls else "")
        picked = f"，选了 {snap.name(p.picked)}" if p.picked else "，没看清选了哪个"
        out.append((p.t0, f"{'海克斯' if p.kind == 'augment' else '选装备'} {said}{picked}（想了 {round(p.t1 - p.t0)} 秒）"))
    return out


def _items(r: Round, snap: Snapshot) -> list[tuple[float, str]]:
    words = {"gain": "装备栏多了", "use": "带上或用掉", "craft": "合成"}
    grouped: dict[tuple[float, str], list[str]] = {}
    for e in r.items:
        grouped.setdefault((e.t, e.kind), []).append(snap.name(e.item))
    return [(t, f"{words[kind]} {'、'.join(names)}") for (t, kind), names in grouped.items()]


def _shops(game: Game, r: Round, readings: Sequence[Reading], snap: Snapshot) -> list[tuple[float, str]]:
    """每批商店一行：里面有谁、买了谁、买完剩多少钱。"""
    cost = {u.id: u.cost for u in snap.units.values()}
    turns = [(e.t, e.kind) for e in shop_events(readings, [x.t0 for x in game.rounds], cost)
             if e.kind in ("roll", "refresh") and r.t0 - 1 <= e.t < r.t1]
    shops, gold = [x for x in readings if x.kind == "shop"], spans(readings, "gold", game.t1)
    if not turns or turns[0][0] > r.t0 + SOON:
        turns.insert(0, (r.t0, "still"))              # 商店锁着，或者回合开头没看到
    out = []
    for k, (t, kind) in enumerate(turns):
        until = turns[k + 1][0] if k + 1 < len(turns) else r.t1
        shown = next((x.value for x in reversed(shops) if x.t <= t + 1e-6), [])
        names = "、".join("空" if u == "" else "?" if u is None else snap.short_name(u) for u in shown)
        # 按金币推出来的，是换下一批之前那一瞬间买的，时间和下一批一样
        mine = [e for e in r.bought if (t < e.t <= until if e.guessed else t <= e.t < until) or (k == 0 and e.t <= t)]
        bought = [snap.short_name(e.unit) + ("（按金币推的）" if e.guessed else "") for e in mine]
        left = at(gold, until - SOON)
        if kind == "still" and not bought:
            continue
        word = {"roll": "搜牌", "refresh": "自动刷新", "still": "商店"}[kind]
        out.append((t, f"{word} {names or '没看清'}" + (f"｜买 {'、'.join(bought)}" if bought else "") + (f"｜剩 {left} 金" if left is not None else "")))
    return out


def _board(r: Round, snap: Snapshot) -> list[str]:
    lines = []
    if r.board:
        units = "、".join(snap.short_name(u) + (f" {r.stars[u]} 星" if r.stars.get(u, 1) > 1 else "")
                         + ("" if u in r.fought or r.board.chance.get(u, 1.0) >= 0.85 else "？") for u in r.board.units)
        lines.append(f"  棋盘 {units}")
    moves = "，".join(f"{word} {'、'.join(map(snap.short_name, who))}" for word, who in (("上", r.entered), ("下", r.left)) if who)
    if moves:
        lines.append(f"  和上回合比 {moves}")
    if r.fought:
        lines.append("  伤害从高到低 " + "、".join(map(snap.short_name, r.fought)))
    return lines
