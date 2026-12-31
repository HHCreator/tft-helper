"""一个回合的流水账：按先后写升级、每次商店里有谁和买了谁、装备、海克斯，最后是打完时的棋盘。

看他为什么在这一回合变阵时用。一回合十来行，不用打开整局的 JSON。
"""

from __future__ import annotations

from typing import Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import ROLL_COST, SAME_MOMENT, Game, Round, Span, at, levels
from tft_helper.vod.reader import Reading
from tft_helper.vod.report import clock
from tft_helper.vod.stock import hands
from tft_helper.vod.unlock import errand_text

SOON = 0.6                    # 同时发生的几件事，读出来可能差这么多秒
CLOSE = 5.0                   # 捡到的钱，前后差不到这么多秒的写成一行


def story(game: Game, stage: str, readings: Sequence[Reading], snap: Snapshot) -> str:
    r = next((r for r in game.rounds if r.stage == stage), None)
    if r is None:
        return f"{stage}：没有这一回合"
    mine = [x for x in readings if game.t0 - 1 <= x.t < game.t1]
    events = [*_levels(r, mine, game.t1), *_picks(game, r, snap), *_items(r, snap), *_shops(game, r, snap), *_sales(game, r, snap)]
    money = "" if r.gold_start is None else f"{r.gold_start} 金"
    head = f"{stage}（{clock(r.t0)} 起 {round(r.t1 - r.t0)} 秒）" + " ".join(
        x for x in (f"{r.level_start} 级" if r.level_start else "", money, f"{r.health} 血" if r.health is not None else "") if x)
    lines = [f"  +{max(0, round(t - r.t0))} 秒 {what}" for t, what in sorted(events, key=lambda e: e[0])]
    return "\n".join([head, *lines, *_board(game, r, snap)])


def _levels(r: Round, readings: Sequence[Reading], end: float) -> list[tuple[float, str]]:
    found = levels(readings, end)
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
    words = {"gain": "装备栏多了", "turn": "随机变成了", "use": "带上或用掉", "craft": "合成"}
    grouped: dict[tuple[float, str], list[str]] = {}
    for e in r.items:
        grouped.setdefault((e.t, e.kind), []).append(snap.name(e.item))
    return [(t, f"{words[kind]} {'、'.join(names)}") for (t, kind), names in grouped.items()]


def _shops(game: Game, r: Round, snap: Snapshot) -> list[tuple[float, str]]:
    """每批商店一行：里面有谁、买了谁、买完剩多少钱。"""
    out = []
    for k, offer in enumerate(r.offers):
        t, until = offer.t, r.offers[k + 1].t if k + 1 < len(r.offers) else r.t1
        names = "、".join("空" if u == "" else "?" if u is None else snap.short_name(u) for u in offer.units)
        # 按金币推出来的，是换下一批之前那一瞬间买的，时间和下一批一样
        mine = [e for e in r.bought if (t < e.t <= until if e.guessed else t <= e.t < until) or (k == 0 and e.t <= t)]
        bought = [snap.short_name(e.unit) + ("（按金币推的）" if e.guessed else "") for e in mine]
        rolled = k + 1 < len(r.offers) and r.offers[k + 1].kind == "roll"
        left = _before_roll(game.gold, until) if rolled else at(game.gold, until - SOON)
        if offer.kind == "still" and not bought:
            continue
        word = {"roll": "搜牌", "refresh": "自动刷新", "still": "商店"}[offer.kind]
        out.append((t, f"{word} {names or '没看清'}" + (f"｜买 {'、'.join(bought)}" if bought else "") + (f"｜剩 {left} 金" if left is not None else "")))
    return out


def _before_roll(gold: Sequence[Span], t: float) -> int | None:
    """t 那一刻搜了牌，搜之前剩多少钱：看搜的时候少到几块，加回 2 块。刚买完就搜的，不这么算会漏掉买牌的钱。"""
    for before, now in zip(reversed(gold[:-1]), reversed(gold[1:])):
        if abs(now.t0 - t) <= SAME_MOMENT and now.value < before.value:
            return before.value if before.value - now.value < ROLL_COST else now.value + ROLL_COST      # 少得不够 2 块：同时捡到了钱
    return at(gold, t)          # 免费的搜牌


def _sales(game: Game, r: Round, snap: Snapshot) -> list[tuple[float, str]]:
    """金币自己多了几块：多半卖了谁；对不上价钱的就是捡到的，挨着的几次合成一行。

    一回合里卖了好几张一样贵的，看不出谁先谁后，就把名字都写上。"""
    out: list[tuple[float, str]] = []
    found: list[tuple[float, float, int]] = []      # 捡到的：(从什么时候, 到什么时候, 一共几块)
    mine = [(sale, gone) for sale, gone in hands(game, snap)[1] if r.t0 <= sale.t < r.t1]
    alike: dict[int, list[str]] = {}
    for sale, gone in mine:
        if len(gone) == 1 and snap.short_name(gone[0][0]) not in alike.setdefault(sale.gold, []):
            alike[sale.gold].append(snap.short_name(gone[0][0]))
    for sale, gone in mine:
        if gone:
            who = "、".join(snap.short_name(u) + (f" {n} 张" if n > 1 else "") for u, n in gone)
            if len(gone) == 1 and len(alike[sale.gold]) > 1:
                who = " 或 ".join(alike[sale.gold])
            out.append((sale.t, f"卖牌 +{sale.gold} 金，多半是 {who}"))
        elif found and sale.t - found[-1][1] <= CLOSE:
            found[-1] = found[-1][0], sale.t, found[-1][2] + sale.gold
        else:
            found.append((sale.t, sale.t, sale.gold))
    return out + [(t, f"多了 {gold} 金") for t, _, gold in found]


def _board(game: Game, r: Round, snap: Snapshot) -> list[str]:
    lines = []
    if r.board:
        units = "、".join(snap.short_name(u) + (f" {r.stars[u]} 星" if r.stars.get(u, 1) > 1 else "")
                         + ("" if u in r.fought or r.board.chance.get(u, 1.0) >= 0.85 else "？") for u in r.board.units)
        lines.append(f"  棋盘 {units}")
    moves = "，".join(f"{word} {'、'.join(map(snap.short_name, who))}" for word, who in (("上", r.entered), ("下", r.left)) if who)
    if moves:
        lines.append(f"  和上回合比 {moves}")
    lines += [f"  {errand_text(e, snap)}" for e in game.errands if any(r.stage == stage for _, stage in e.passing)]
    if r.fought:
        lines.append("  伤害从高到低 " + "、".join(map(snap.short_name, r.fought)))
    return lines
