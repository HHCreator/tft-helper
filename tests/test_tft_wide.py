"""多开羁绊、史密奇路线（wide.py、kit/smeech_cli.py）。"""

from __future__ import annotations

import dataclasses
import json
from itertools import combinations

import httpx
import pytest

from pair_fake import FakeExplorers
from tft_helper import wide
from tft_helper.data.tactics import TacticsClient
from tft_helper.kit import cli, smeech_cli
from tft_helper.kit.cache import CachingClient
from tft_fake import fake, snap  # noqa: F401  （fixture）

THRESH = "431004"                    # 古典乐 锤石，最终阵容里有史密奇


def others(comp):
    return [u for u in comp.units if u != wide.SMEECH]


def test_goal_is_read_from_the_unlock_condition(snap):
    assert wide.goal_of(snap) == 9
    plain = {**snap.units, wide.SMEECH: dataclasses.replace(snap.units[wide.SMEECH], unlock="")}
    assert wide.goal_of(dataclasses.replace(snap, units=plain)) == 0
    assert wide.goal_of(dataclasses.replace(snap, units={})) == 0


def test_only_traits_of_more_than_one_unit_count(snap):
    on = wide.active(snap, ["DA_Ziggs19", "DA_Bard19", "DA_Lucian19", "DA_Zeri19", "DA_Amumu19"])
    assert "DA_Swiftstriker19" in on and not [t for t in on if snap.traits[t].unique]
    assert "DA_Arcanist19" not in on and "DA_Arcanist19" in wide.active(snap, ["DA_Ziggs19"], ["DA_Arcanist19"])    # 加一个纹章


@pytest.mark.parametrize("goal", [8, 9])
def test_fewest_changes(snap, goal):
    comp = snap.comp(THRESH)
    keep = comp.carries[:2]
    found = wide.swaps(snap, others(comp), goal=goal, keep=keep)
    assert found and len({frozenset(x.add) for x in found}) == len(found)
    for x in found:
        assert set(keep) <= set(x.board) and wide.SMEECH not in x.board and len(x.board) <= 9
        assert len(x.traits) >= goal and set(x.traits) == set(wide.active(snap, x.board))
        assert set(x.board) == set(others(comp)) - set(x.out) | set(x.add)
        assert not [u for u in x.add if snap.units[u].unlock]                    # 要先解锁的不叫他去买
        assert x.gold == sum(snap.unit_cost(u) for u in x.add)
    # 少换一个，一种种试也凑不出来
    fewer, pool = len(found[0].add) - 1, [u.id for u in snap.units.values() if u.cost and not u.unlock and u.id not in comp.units]
    drop = max(0, len(others(comp)) + fewer - 9)
    for out in combinations([u for u in others(comp) if u not in keep], drop):
        rest = [u for u in others(comp) if u not in out]
        assert all(len(wide.active(snap, [*rest, *add])) < goal for add in combinations(pool, fewer))


def test_units_in_hand_come_first(snap):
    comp = snap.comp(THRESH)
    plain, second, *_ = wide.swaps(snap, others(comp), goal=8, keep=comp.carries[:2])
    assert plain.paid == len(plain.add) and plain.gold > 0
    owned = wide.swaps(snap, others(comp), goal=8, keep=comp.carries[:2], have=second.add)[0]
    assert owned.paid == owned.gold == 0 and set(owned.add) == set(second.add)
    # 手里的纹章顶一个人，换得更少或者一样多
    assert len(wide.for_comp(snap, comp, emblems=["DA_Juggernaut19", "DA_Swiftstriker19"])[0].add) <= len(wide.for_comp(snap, comp)[0].add)


def test_nothing_to_change_and_impossible(snap):
    comp = snap.comp(THRESH)
    done = wide.swaps(snap, others(comp), goal=len(wide.active(snap, others(comp))))
    assert done[0].add == done[0].out == () and done[0].lost == 0
    assert wide.swaps(snap, others(comp), goal=20) == []


# ---- 命令行 ----

@pytest.fixture
def run(fake, tmp_path, monkeypatch, capsys):
    sites = FakeExplorers()
    carry = "DA_Thresh19"
    sites.boards = [sites.boards[0]._replace(units={carry: 2, wide.SMEECH: 1}, place=3), sites.boards[1]._replace(units={carry: 2}, place=6)]
    monkeypatch.setattr(cli, "CachingClient", lambda *a, **k: CachingClient(*a, transport=httpx.MockTransport(fake.handler), directory=tmp_path, **k))
    monkeypatch.setattr(smeech_cli, "TacticsClient", lambda **k: TacticsClient(**(k | {"directory": tmp_path}), transport=httpx.MockTransport(sites.handler)))

    def _run(*argv: str) -> tuple[int, str, str]:
        code = cli.main(["smeech", *argv])
        return code, *capsys.readouterr()

    _run.sites = sites
    return _run


def test_cli_table_and_one_comp(run):
    code, out, err = run()
    assert code == 0 and err == "" and "开着 9 个非单人羁绊" in out
    row = next(line for line in out.splitlines() if f"[{THRESH}]" in line)
    assert row.startswith("S* ") and "-2.00" in row and "33%" in row and "换上" in row       # 有他 3 名，平时 5 名
    code, out, _ = run("锤石")
    assert code == 0 and "主 C 有史密奇时平均 3.00，比平时 -2.00" in out and "1. " in out and "多开" in out
    _, out, _ = run("锤石", "--json", "--top", "2")
    comp = json.loads(out)["comps"][0]
    assert comp["has_smeech"] and 1 <= len(comp["swaps"]) <= 2 and len(comp["swaps"][0]["traits"]) >= 9


def test_cli_without_tactics_tools_still_finds_swaps(run):
    run.sites.down.add("tactics.tools")
    code, out, err = run("锤石")
    assert code == 0 and "tactics.tools 返回 HTTP 503" in err and "1. " in out
    assert run("锤石", "--have", "没这个人")[0] == 1
