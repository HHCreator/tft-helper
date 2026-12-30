"""棋子搭配（data/pairs.py、kit/pair_cli.py）。棋盘是编的，见 pair_fake.py；不联网。"""

from __future__ import annotations

import dataclasses
import json
import time

import httpx
import pytest

from pair_fake import ARCANIST, EMO, JHIN, KENNEN, LUCIAN, SWIFT, THRESH, ZIGGS, FakeExplorers
from tft_helper.data import pairs as pairing
from tft_helper.data.metatft import MetaTftClient
from tft_helper.data.pairs import Pairs, fetch_pairs, load_pairs, minus, pairs_due
from tft_helper.data.tactics import SiteError, TacticsClient
from tft_helper.kit import cli, pair_cli
from tft_helper.kit.cache import CachingClient
from tft_fake import fake, snap  # noqa: F401  （fixture）


@pytest.fixture
def sites(monkeypatch) -> FakeExplorers:
    monkeypatch.setattr(pairing, "LEAST_UNIT", 100)
    return FakeExplorers()


def fetch(sites, snap, directory, **more):
    transport = httpx.MockTransport(sites.handler)
    return fetch_pairs(snap, meta=MetaTftClient(transport=transport), tactics=TacticsClient(transport=transport), directory=directory, **more)


# ---- 数对不对 ----

def test_final_boards_come_from_tactics_tools(sites, snap, tmp_path):
    pairs, problems = fetch(sites, snap, tmp_path)
    assert problems == [] and (pairs.final.source, pairs.early.source) == ("tactics.tools", "MetaTFT")
    around = pairs.final.units[ZIGGS]
    whole = (3000 + 10000 + 3000 + 9800 + 8000 + 50) / 6050
    assert around.base == (6050, pytest.approx(whole))

    mate = pairs.mate(ZIGGS, JHIN)
    assert mate.count == 1050 and mate.avg == pytest.approx(3050 / 1050)
    assert mate.gain == pytest.approx(3050 / 1050 - whole) and mate.share == pytest.approx(1050 / 6050)
    # beyond 再减去烬本身比所有人好多少
    assert mate.beyond == pytest.approx(mate.gain - (7050 / 2050 - 4.5))

    trait = pairs.trait(ZIGGS, SWIFT, 2)
    assert trait.count == 1000 and trait.avg == 3 and trait.gain < 0
    assert pairs.trait(ZIGGS, SWIFT, 2, star=1) == trait              # 这一份不分星级，写了也按不管几星的给
    assert pairs.item(ZIGGS, "DA_InfinityEdge").gain == pytest.approx(3 - whole)


def test_early_boards_only_count_levels_five_to_seven_and_split_by_star(sites, snap, tmp_path):
    pairs, _ = fetch(sites, snap, tmp_path)
    assert pairs.early.units[ZIGGS].base[0] == 3050
    assert pairs.trait(ZIGGS, SWIFT, 1, early=True).count == 2000
    one, two = pairs.trait(ZIGGS, SWIFT, 1, star=1, early=True), pairs.trait(ZIGGS, SWIFT, 1, star=2, early=True)
    assert (one.count, one.avg) == (1400, 7) and (two.count, two.avg) == (600, pytest.approx(5))
    assert one.gain == pytest.approx(7 - (9800 + 8000) / 2400)        # 和一星时自己的平均比
    assert pairs.trait(KENNEN, SWIFT, 1, star=2, early=True) is None  # 低人口里凯南都是一星的
    assert pairs.mate(ZIGGS, LUCIAN, early=True).avg == 8 and pairs.mate(ZIGGS, THRESH, early=True) is None


def test_what_says_too_little_is_none(sites, snap, tmp_path):
    pairs, _ = fetch(sites, snap, tmp_path)
    assert pairs.mate(ZIGGS, ZIGGS) is None                           # 场上有两个自己，不算搭配
    assert pairs.mate(ZIGGS, JHIN, early=True) is None                # 只有 50 局
    assert pairs.trait(ZIGGS, EMO, 1) is None                         # 独特羁绊等于看那个英雄
    assert pairs.mate("DA_Nobody", ZIGGS) is None and pairs.trait("DA_Nobody", SWIFT, 1) is None
    assert not Pairs() and Pairs().mate(ZIGGS, JHIN) is None


def test_minus():
    assert minus((10, 4.0), (4, 7.0)) == (6, pytest.approx(2.0)) and minus((4, 7.0), (4, 7.0)) == (0, 0.0)


def test_three_conditions_at_once(sites, snap):
    client = TacticsClient(transport=httpx.MockTransport(sites.handler))
    around = pairing.around_tactics(client, snap, [ZIGGS, KENNEN], [(ARCANIST, 1)])
    assert around.base == (1000, 3) and set(around.mates) == {JHIN} and set(around.items) == {"DA_InfinityEdge"}
    with pytest.raises(ValueError):
        client.explore(3, ["u-a-0"] * 4)


# ---- 存、读、出错 ----

def test_saved_pairs_are_read_without_the_network(sites, snap, tmp_path):
    steps = []
    pairs, _ = fetch(sites, snap, tmp_path, progress=lambda *step: steps.append(step))
    asked = len(sites.requests)
    again = load_pairs(snap, tmp_path)
    assert len(sites.requests) == asked and steps[-1][0] == steps[-1][1] > 0
    for early in (False, True):
        for other in (JHIN, KENNEN, LUCIAN):
            assert (again.mate(ZIGGS, other, early) is None) == (pairs.mate(ZIGGS, other, early) is None)
    assert again.trait(ZIGGS, SWIFT, 1, 1, True) == pytest.approx(pairs.trait(ZIGGS, SWIFT, 1, 1, True), abs=0.002)
    assert not pairs_due(again) and pairs_due(Pairs())
    old = dataclasses.replace(again.early, made=time.time() - 3 * 86400)
    assert pairs_due(Pairs(again.final, old)) and pairs_due(Pairs(again.final))
    # 换了版本，上个版本的不作数
    assert not load_pairs(dataclasses.replace(snap, patch="19.3"), tmp_path)


def test_one_site_down_keeps_the_other_and_what_was_saved(sites, snap, tmp_path):
    sites.down.add("d3.tft.tools")
    pairs, problems = fetch(sites, snap, tmp_path)
    assert not pairs.final and pairs.early and len(problems) == 1 and "tactics.tools" in problems[0]
    sites.down.clear()
    fetch(sites, snap, tmp_path)
    sites.down = {"tactics.tools", "api-hc.metatft.com"}
    pairs, problems = fetch(sites, snap, tmp_path)
    assert pairs.final and pairs.early and len(problems) == 2


def test_only_the_final_boards(sites, snap, tmp_path):
    """选路的“实时”页只用 tactics.tools 的：不去打扰 MetaTFT，原来存着的低人口那份也不丢。"""
    pairs, problems = fetch(sites, snap, tmp_path, early=False)
    assert problems == [] and pairs.final and not pairs.early and not any("metatft" in str(r.url) for r in sites.requests)
    assert pairs_due(pairs) and not pairs_due(pairs, early=False) and pairs_due(Pairs(), early=False)
    both, _ = fetch(sites, snap, tmp_path)
    again, _ = fetch(sites, snap, tmp_path, early=False)
    assert again.early.made == pytest.approx(both.early.made) and again.final.made > both.final.made


def test_a_few_missing_units_are_skipped(sites, snap, tmp_path, monkeypatch):
    monkeypatch.setattr(pairing, "SPOILED", 0.3)
    sites.broken.add(f"u-{THRESH}")
    pairs, problems = fetch(sites, snap, tmp_path)
    assert problems == [] and THRESH not in pairs.final.units and ZIGGS in pairs.final.units


def test_broken_saved_file_is_ignored(snap, tmp_path):
    pairing.write_cache(pairing._path(snap, tmp_path), {"final": {"source": "x"}})
    assert not load_pairs(snap, tmp_path)


@pytest.mark.parametrize("page", ["改版了", '<script id="__NEXT_DATA__" type="application/json">{"props": {}}</script>'])
def test_changed_page_says_so(page):
    client = TacticsClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page)))
    with pytest.raises(SiteError, match="变了|改版"):
        client.overview(3)


# ---- 命令行 ----

@pytest.fixture
def run(fake, sites, tmp_path, monkeypatch, capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        return (sites if "/tft-explorer-api/" in request.url.path else fake).handler(request)

    monkeypatch.setattr(cli, "CachingClient", lambda *a, **k: CachingClient(*a, transport=httpx.MockTransport(handler), directory=tmp_path, **k))
    monkeypatch.setattr(pair_cli, "TacticsClient", lambda **k: TacticsClient(**(k | {"directory": tmp_path}), transport=httpx.MockTransport(sites.handler)))

    def _run(*argv: str) -> tuple[int, str, str]:
        code = cli.main(["pair", *argv])
        return code, *capsys.readouterr()

    return _run


def test_cli_lists_mates_traits_and_items(run):
    code, out, err = run("吉格斯")
    assert code == 0 and err == ""
    assert "【吉格斯】 全部（tactics.tools）平均 5.60，6,050 局" in out and "5 到 7 级（MetaTFT）平均 6.84，3,050 局" in out
    line = next(row for row in out.splitlines() if row.endswith("| 凯南1"))
    assert "3,000" in line and "2,000" in line
    assert "迅击鼓手3" in out and "成装：无尽之刃（-2.60，1,000）" in out


def test_cli_with_conditions_and_json(run):
    code, out, _ = run("吉格斯", "迅击鼓手2", "--json", "--sort", "gain")
    data = json.loads(out)
    assert code == 0 and data["conditions"] == ["吉格斯", "迅击鼓手2"] and data["final"]["count"] == 4000
    assert [u["id"] for u in data["units"]] == [LUCIAN, KENNEN] and data["traits"] == []


@pytest.mark.parametrize("words, says", [
    ((), "写 1 到 3 个"), (("吉格斯", "凯南", "烬", "锤石"), "写 1 到 3 个"), (("迅击鼓手1",), "至少要 2 个人"),
])
def test_cli_explains_wrong_words(run, words, says):
    code, _, err = run(*words)
    assert code == 1 and says in err


def test_cli_when_sites_are_down(run, sites):
    sites.down.add("tactics.tools")
    code, out, err = run("吉格斯")
    assert code == 0 and "注意：tactics.tools 返回 HTTP 503" in err and "5 到 7 级" in out
    sites.down.add("api-hc.metatft.com")
    code, _, _ = run("烬")
    assert code == 2
