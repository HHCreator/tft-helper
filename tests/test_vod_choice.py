"""录像识别：手里的什么东西早就指着他最后走的那条路，合起来各占多少分量。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace

import numpy as np
import pytest

from test_vod_digest import EDGE, played
from tft_fake import ASHE, DRAVEN, THRESH, details, planner, snap  # noqa: F401 — fixture
from vod_fake import en, table, units, zh  # noqa: F401 — fixture
from tft_helper.dev.routes import Hand
from tft_helper.vod import choice as C
from tft_helper.vod import digest as D
from tft_helper.vod import summary as S
from tft_helper.vod.game import build


def test_every_route_is_scored_by_what_is_in_hand(zh, planner):
    """第一行是他最后走的；装备用得上几件，关键牌凑齐几成，场上留得下几个，海克斯和纹章指着它几样，主要英雄解锁了没有。"""
    comp, ashe = zh.comp(DRAVEN), units("Ashe")[0]
    hand = Hand(Counter([EDGE]), copies={units("Draven")[0]: 9}, sealed=frozenset(units("Thresh")))
    trait, helper = comp.name_ids[0], comp.augments[0].id if comp.augments else "没有"
    found = C.choice(planner, hand, comp, on=[*comp.units[:3], ashe], augments=[helper], toward=[trait])
    row = dict(zip(C.FACTORS, found.rows[0]))
    assert len(found.rows) == 4 and row["场上的人"] == 3 and row["海克斯和纹章"] == 1 + bool(comp.augments) and row["解锁了"] == 1
    assert row["装备"] == pytest.approx(planner.stats[DRAVEN].items[EDGE]) and row["关键牌"] >= 0.5 and row["平时名次"] <= -comp.avg + 0.5
    rows = {c: dict(zip(C.FACTORS, C.choice(planner, hand, zh.comp(c), on=[ashe]).rows[0])) for c in (THRESH, ASHE)}
    assert rows[THRESH]["解锁了"] == 0 and rows[ASHE]["场上的人"] == 1 and rows[THRESH]["关键牌"] == 0
    assert C.choice(planner, hand, zh.comps[-1]) is None                                    # 没有详情的阵容


def test_the_route_he_took_gets_no_head_start(zh, planner):
    """他走的那条只是排在第一行：换谁当他走的，每条路的打分都一样，热门也不会因为是他走的就翻倍。"""
    hand = Hand(Counter([EDGE]))
    took = {c.id: C.choice(planner, hand, c, on=units("Ashe")) for c in planner.comps}
    assert len({tuple(sorted(x.rows)) for x in took.values()}) == 1 and len({x.rows[0] for x in took.values()}) > 1
    hot = C.FACTORS.index("热门")
    assert sum(math.exp(row[hot]) for row in took[DRAVEN].rows) == pytest.approx(sum(c.share for c in planner.comps))


def test_learning_finds_what_the_choices_follow():
    """编 40 次选择：选的总是关键牌和场上的人合起来最好的那条。学出来的分量这两样最大，猜没见过的局也比只看一样准。"""
    rng = np.random.default_rng(3)

    def one() -> C.Choice:
        x = rng.normal(size=(30, len(C.FACTORS)))
        first = int((x[:, 1] + x[:, 2] + rng.normal(scale=0.3, size=30)).argmax())
        return C.Choice(tuple(map(tuple, x[[first, *(k for k in range(30) if k != first)]].tolist())))

    found = [one() for _ in range(40)]
    report = C.study(found)
    assert set(sorted(report.weights, key=report.weights.get)[-2:]) == {"关键牌", "场上的人"} and abs(report.weights["热门"]) < 0.5
    assert report.together > 0.85 > max(report.alone.values()) and report.luck == pytest.approx(0.1) and report.alone["热门"] < 0.3
    assert "解锁了" not in report.alone and C.study(found[:5]) is None
    odd = [*found, *(C.Choice(x.rows[::-1]) for x in found[:12])]                 # 还有一位乱选的：不拿他自己的局去猜他
    together = C.study(odd, ["甲"] * 20 + ["乙"] * 20 + ["丙"] * 12).together
    assert together < report.together and C.study(found, ["甲"] * 40).together == report.together
    first, second = C.said("3-5", report, 选路=0.5)
    assert first.startswith("  3-5（40 局）只看装备 ") and first.endswith("，选路 50%，随便猜 10%") and second.startswith("    合起来时的分量：")


def test_the_drafted_weights_are_scored_on_every_route():
    """定死的分量：场上的人、装备都指着他走的那条就算猜中，都指着别的几条就没猜中；热门、平时名次不算分。"""
    def one(on: float, items: float, hot: float) -> C.Choice:
        mine = tuple({"场上的人": on, "装备": items, "热门": hot}.get(name, 0.0) for name in C.FACTORS)
        other = tuple({"场上的人": 2.0, "装备": 1.0, "热门": -3.0}.get(name, 0.0) for name in C.FACTORS)
        return C.Choice((mine, *[other] * 4, *[(0.0,) * len(C.FACTORS)] * 5))

    for stage in C.DRAFT:
        assert C.drafted(stage, one(5, 2, -9)) == 1 and C.drafted(stage, one(1, 0, 0)) == 0
        assert C.drafted(stage, one(2, 1, -3)) == pytest.approx(3 / 5) and set(C.DRAFT[stage]) <= set(C.FACTORS)


def test_the_summary_compares_each_clue_with_the_planner(zh, table, planner):
    """只算现在这个版本的、定下来以前的；场上的人用上回合的，海克斯是这回合开头就选了的。"""
    rows, end = played(zh, table)
    d = D.digest(build(rows, zh, table, end)[0], zh, planner)
    at = {p.stage: dict(zip(C.FACTORS, p.choice.rows[0])) for p in d.points}
    assert d.settled == "4-2" and at["4-2"]["场上的人"] == 1 and at["5-1"]["场上的人"] == 6      # 4-2 那回合才换上来的，开始时还是原来那几个
    said = S._guessed([d] * 10 + [replace(d, old="2026-12-10")])
    assert said[0].startswith("他最后走的那条，早早就排得进前 3 吗") and [line[:9] for line in said[1::2]] == ["  3-2（10 ", "  3-5（10 ", "  4-2（10 "]
    assert "，选路 " in said[1] and "，新选路 " in said[1] and S._guessed([d] * 5) == [] and said[1] in S.summary([d] * 10, zh, planner)
