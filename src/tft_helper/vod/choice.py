"""他最后走的那条路，手里的什么东西早就指着它。

每个定阵点把所有的路都按几样东西打分（都是越高越好，这回合开始时的）。手里的几样和新选路（dev/follow.py）看的一样；
另外还有两样和手里有什么无关：平时的平均名次，大家爱不爱玩。

- 只看一样：他最后走的那条能不能排进前几条，和随便换一条路比（Lead）。
- 合起来看：各占多少分量，用条件逻辑回归学（从很多条路里选一条，几样东西加权相加，分越高越可能选它）。
  每次拿别的选手学、猜这一位（只有一位选手时，拿别的局猜这一局），所以猜中几成不是死记出来的，也不是一个人的习惯。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean
from typing import Iterable, Sequence

import numpy as np

from tft_helper.data.models import Comp
from tft_helper.dev import follow
from tft_helper.dev.routes import Hand, Planner, Round

SHOWN_ROUTES = 3              # 前几条里有它就算猜中；和选路列几条一样
EVEN = 0.1                    # 装备用得上几件、关键牌凑齐几成，差这么点的算一样
FACTORS = (*follow.FACTORS, "平时名次", "热门")
ALONE = tuple(name for name in FACTORS if name != "解锁了")     # 能单独拿来猜的：解锁了的一大堆，单看它猜不出来
TOGETHER = "合起来"             # 照新选路的分量加起来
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


def choice(planner: Planner, hand: Hand, comp: Comp) -> Choice | None:
    """没有 comp 的详情时是 None。先不管他走的是哪条，照新选路那样分好路、打好分，再把他那条挪到最前面：不能因为是他走的就多占便宜。"""
    if comp.id not in planner.stats:
        return None
    found = follow.lines(planner, hand, {c.id: c for c in (*planner.comps, comp)}.values())
    found.sort(key=lambda line: all(c.id != comp.id for c in line.comps))
    return Choice(tuple((*line.scores, max(-(c.avg + planner.gaps.get(c.id, 0.0) / 2) for c in line.comps),
                         math.log(max(1e-4, sum(c.share for c in line.comps)))) for line in found))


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


def pointing(found: Choice | None, now: Round) -> tuple[str, ...]:
    """这时单看哪几样，他最后走的那条多半排得进前几条；照新选路的分量加起来也排得进的，最后写上 TOGETHER。"""
    if found is None:
        return ()
    weights = next(w for since, w in reversed(follow.WEIGHTS) if now >= since)
    names, rows = follow.FACTORS, [row[:len(follow.FACTORS)] for row in found.rows]
    seen = {name: (scores, EVEN if k < 2 else 1e-9) for k, (name, scores) in enumerate(zip(names, zip(*rows))) if name in ALONE}
    seen[TOGETHER] = [sum(weights.get(name, 0.0) * x for name, x in zip(names, row)) for row in rows], 1e-9
    return tuple(name for name, (scores, even) in seen.items()
                 if max(scores) - min(scores) > even and _hit(*_place(scores, scores[0], even)) >= 0.5)      # 条条一样的看不出方向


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


@dataclass(frozen=True)
class Report:
    """一个定阵点上，很多局合起来：每样东西单独看、合起来看，能猜中几成。"""

    games: int
    alone: dict[str, float]              # 只看一样，前几条里有他最后走的那条的机会
    together: float                      # 合起来看的
    luck: float                          # 随便猜的
    weights: dict[str, float]            # 合起来看时，每样多一份（一件装备、一个人……）加几分
    spreads: dict[str, float]            # 每样平时起伏多大（标准差）：分量乘上它，才看得出哪样最要紧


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
    return Report(len(found), alone, together, mean(SHOWN_ROUTES / len(x) for x in raw),
                  dict(zip(FACTORS, (learn(tables) / scale).tolist())), dict(zip(FACTORS, scale.tolist())))


def said(stage: str, report: Report, **others: tuple[float, float]) -> list[str]:
    """一个定阵点两行：各能猜中几成，合起来时各占多少分量。others：别的办法 (前几条里有几成, 首选就是的几成)，一起写上。"""
    more = "".join(f"，{name} {share:.0%}（首选 {first:.0%}）" for name, (share, first) in others.items())
    return [f"  {stage}（{report.games} 局）只看" + "、".join(f"{name} {share:.0%}" for name, share in report.alone.items())
            + f"；合起来 {report.together:.0%}{more}，随便猜 {report.luck:.0%}",
            "    合起来时每多一份加几分（乘上平时的起伏）：" + "、".join(
                f"{name} {report.weights[name]:+.2f}（{size:+.1f}）" for name, size in sorted(
                    ((name, weight * report.spreads[name]) for name, weight in report.weights.items()), key=lambda x: -abs(x[1])))]
