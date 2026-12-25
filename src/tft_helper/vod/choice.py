"""他最后走的那条路，手里的什么东西早就指着它。

每个定阵点把所有的路都按几样东西打分（都是越高越好，这回合开始时的）：装备用得上几件，关键牌凑齐几成，场上的人留得下几个，
海克斯和纹章指着它的有几样，主要英雄解锁了没有；还有两样和手里有什么无关：平时的平均名次，大家爱不爱玩。

- 只看一样：他最后走的那条能不能排进前几条，和随便换一条路比（Lead）。
- 合起来看：各占多少分量，用条件逻辑回归学（从很多条路里选一条，几样东西加权相加，分越高越可能选它）。
  每次拿别的选手学、猜这一位（只有一位选手时，拿别的局猜这一局），所以猜中几成不是死记出来的，也不是一个人的习惯。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean
from typing import Any, Collection, Iterable, Sequence

import numpy as np

from tft_helper.data.models import Comp
from tft_helper.dev.routes import Hand, Planner
from tft_helper.vod.game import same_line

SHOWN_ROUTES = 3              # 前几条里有它就算猜中；和选路列几条一样
EVEN = 0.1                    # 装备用得上几件、关键牌凑齐几成，差这么点的算一样
FACTORS = ("装备", "关键牌", "场上的人", "海克斯和纹章", "解锁了", "平时名次", "热门")
ALONE = FACTORS[:4] + FACTORS[5:]     # 能单独拿来猜的：解锁了的一大堆，单看它猜不出来
DRAFT = {                     # 新选路每样占多少分量，2026-12-25 照头 57 局定死：以后的新录像只拿来给它打分，打过分的不能再拿来改它
    "3-2": {"装备": 0.6, "场上的人": 0.5, "海克斯和纹章": 0.3, "解锁了": 0.2},
    "3-5": {"装备": 0.6, "场上的人": 0.8, "海克斯和纹章": 0.4, "解锁了": 0.4},
    "4-2": {"装备": 0.6, "场上的人": 0.8, "海克斯和纹章": 0.2, "解锁了": 1.0, "关键牌": 0.4},
}
RIDGE = 1.0                   # 局数不多，分量往 0 收一点，免得把凑巧当规律
MIN_GAMES = 10                # 至少这么多局才学分量


@dataclass(frozen=True)
class Lead:
    """不管阵容强弱，只看手里的一样东西，他最后走的那条路排第几。"""

    name: str                                        # 看什么：装备、关键牌
    rank: int                                        # 比它好的有几条，加一
    ties: int                                        # 和它差不多的一共几条，算上它自己
    hit: float                                       # 差不多的里面随便排，它排进前几条（SHOWN_ROUTES）的机会
    luck: float                                      # 随便换一条路，这个机会平均是多少


@dataclass(frozen=True)
class Choice:
    """一个定阵点上的所有路：一条一行，列是 FACTORS。第一行是他最后走的。"""

    rows: tuple[tuple[float, ...], ...]


def choice(planner: Planner, hand: Hand, comp: Comp, on: Collection[str] = (), augments: Collection[str] = (),
           toward: Collection[str] = ()) -> Choice | None:
    """on：场上有谁；augments：选了哪些海克斯；toward：海克斯、纹章指着的羁绊和英雄。没有 comp 的详情时是 None。

    同一套牌 MetaTFT 常常拆成几个阵容，算一条路，每样取里面最好的。"""
    if comp.id not in planner.stats:
        return None
    lines: list[list[Comp]] = []             # 先不管他走的是哪条，照大家爱玩的先后分好，再把他那条挪到最前面：不能因为是他走的就多占便宜
    for c in sorted({c.id: c for c in (*planner.comps, comp)}.values(), key=lambda c: (-c.share, c.id)):
        line = next((x for x in lines if same_line(x[0], c)), None)
        if line is None:
            lines.append([c])
        else:
            line.append(c)
    lines.sort(key=lambda line: all(c.id != comp.id for c in line))

    def cards(c: Comp) -> float:
        keys = planner.keys(c)
        return sum(k.weight * min(1.0, (hand.copies or {}).get(k.unit, 0) / k.need) for k in keys) / (sum(k.weight for k in keys) or 1)

    def scores(c: Comp) -> tuple[float, ...]:
        named = {*c.name_ids, *c.units, *(t.id for t in c.traits)}
        return (
            sum(min(1.0, rate) for _, rate in planner.items(c, hand)), cards(c), float(len(set(on) & set(c.units))),
            float(len(set(toward) & named) + len(set(augments) & {a.id for a in c.augments})),
            float(not any(u in hand.sealed for u in planner.main(c))), -(c.avg + planner.gaps.get(c.id, 0.0) / 2),
        )

    rows = []
    for line in lines:
        best = tuple(max(column) for column in zip(*map(scores, line)))
        rows.append((*best, math.log(max(1e-4, sum(c.share for c in line)))))
    return Choice(tuple(rows))


def leads(found: Choice | None) -> tuple[Lead, ...]:
    """他最后走的只看手里的装备、只看手里的关键牌各排第几。阵容强弱变了的旧录像也能算。

    手里还没有能定方向的装备，或者还没有哪条路的关键牌，就没有那一样。"""
    out = []
    for k, name in enumerate(FACTORS[:2]) if found else ():
        scores = [row[k] for row in found.rows]
        if max(scores) <= EVEN:
            continue
        places = [_place(scores, mine) for mine in scores]
        hits = [_hit(*place) for place in places]
        out.append(Lead(name, places[0][0] + 1, places[0][1], round(hits[0], 3), round(mean(hits), 3)))
    return tuple(out)


def _place(scores: Iterable[float], mine: float, even: float = EVEN) -> tuple[int, int]:
    """(比 mine 好的有几条, 差不多的有几条，算上它自己)。"""
    scores = list(scores)
    return sum(x > mine + even for x in scores), sum(abs(x - mine) <= even for x in scores)


def _hit(better: int, ties: int) -> float:
    """差不多的里面随便排，排进前几条的机会。"""
    return min(1.0, max(0.0, (SHOWN_ROUTES - better) / ties))


# ---- 合起来看 ------------------------------------------------------------------


def learn(tables: Sequence[np.ndarray], ridge: float = RIDGE) -> np.ndarray:
    """每列占多少分量。tables 一张是一次选择，一行一条路，第一行是选中的；列最好先除以各自的起伏（spread）。"""
    size = tables[0].shape[1]
    out = np.zeros(size)
    for _ in range(100):
        slope, curve = -ridge * out, ridge * np.eye(size)
        for x in tables:
            score = x @ out
            chance = np.exp(score - score.max())
            chance /= chance.sum()
            middle = chance @ x
            slope += x[0] - middle
            curve += (x * chance[:, None]).T @ x - np.outer(middle, middle)
        step = np.linalg.solve(curve, slope)
        out += step * min(1.0, 1.0 / max(1e-9, float(np.abs(step).max())))       # 一步别迈太大
        if np.abs(step).max() < 1e-6:
            break
    return out


def spread(tables: Sequence[np.ndarray]) -> np.ndarray:
    """每列在一次选择里平均起伏多大（标准差）。大家都一样的列是 1。"""
    out = np.sqrt(np.mean([x.var(axis=0) for x in tables], axis=0))
    return np.where(out > 1e-9, out, 1.0)


def drafted(stage: str, found: Choice) -> float:
    """新选路猜中没有：每样先除以这一次所有路之间的起伏，再照 DRAFT 加起来，他最后走的那条排进前几条的机会。"""
    x = np.array(found.rows)
    scores = x / spread([x]) @ np.array([DRAFT[stage].get(name, 0.0) for name in FACTORS])
    return _hit(*_place(scores.tolist(), float(scores[0]), 1e-9))


@dataclass(frozen=True)
class Report:
    """一个定阵点上，很多局合起来：每样东西单独看、合起来看，能猜中几成。"""

    games: int
    alone: dict[str, float]              # 只看一样，前几条里有他最后走的那条的机会
    together: float                      # 合起来看的
    luck: float                          # 随便猜的
    weights: dict[str, float]            # 每样多一个标准差，加多少分


def study(found: Sequence[Choice], players: Sequence[str] = ()) -> Report | None:
    """found 一局一个，players 是每局谁打的。局数太少时是 None。"""
    if len(found) < MIN_GAMES:
        return None
    raw = [np.array(c.rows) for c in found]
    scale = spread(raw)
    tables = [x / scale for x in raw]
    hit = lambda scores: _hit(*_place(scores.tolist(), float(scores[0]), 1e-9))  # noqa: E731
    alone = {name: mean(_hit(*_place(x[:, k].tolist(), float(x[0, k]), EVEN if k < 2 else 1e-9)) for x in raw)
             for k, name in enumerate(FACTORS) if name in ALONE}
    group = list(players) if len(set(players)) > 1 else list(range(len(tables)))
    learned = {one: learn([x for x, g in zip(tables, group) if g != one]) for one in set(group)}
    together = mean(hit(x @ learned[g]) for x, g in zip(tables, group))
    return Report(len(found), alone, together, mean(SHOWN_ROUTES / len(x) for x in raw), dict(zip(FACTORS, learn(tables).tolist())))


def said(stage: str, report: Report, **others: Any) -> list[str]:
    """一个定阵点两行：各能猜中几成，合起来时各占多少分量。others：别的办法猜中几成，一起写上。"""
    more = "".join(f"，{name} {share:.0%}" for name, share in others.items())
    return [f"  {stage}（{report.games} 局）只看" + "、".join(f"{name} {share:.0%}" for name, share in report.alone.items())
            + f"；合起来 {report.together:.0%}{more}，随便猜 {report.luck:.0%}",
            "    合起来时的分量：" + "、".join(f"{name} {weight:+.1f}" for name, weight in sorted(report.weights.items(), key=lambda kv: -abs(kv[1])))]
