"""tools/mtft.py check：MetaTFT 和 tactics.tools、TFT Academy 互相核对。

MetaTFT 用 tests/fixtures/metatft 里的 5 个阵容；另外两个网站的数据是照着真实格式编的小份，不是网站上的内容。
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import httpx
import pytest

from tft_helper.data import tactics
from tft_helper.data.models import Comp, Unit
from tft_helper.kit import check, cli, sites
from tft_helper.kit.cache import CachingClient
from tft_fake import fake, snap  # noqa: F401  （fixture）

THRESH = ["DA_Thresh19", "DA_Jhin19", "DA_Vladimir19", "DA_Mel19", "DA_Galio19", "DA_KSante19", "DA_Nasus19", "DA_Lucian19"]
ASHE = ["DA_Ashe19", "DA_Annie19", "DA_Lulu19", "DA_Taric19", "DA_Zac19", "DA_Yorick19", "DA_Syndra19", "DA_Ziggs19"]
QIYANA = ["DA_Qiyana19", "DA_Evelynn19", "DA_Gragas19", "DA_Ekko19", "DA_Graves19", "DA_KSante19", "DA_Kennen19"]
DRAVEN = ["DA_Draven19", "DA_Braum19", "DA_KaiSa19", "DA_Swain19", "DA_Vayne19", "DA_Illaoi19", "DA_Olaf19"]   # KaiSa 的大小写和 MetaTFT 不一样
KAYN = ["DA_Kayn19", "DA_Katarina19", "DA_Sett19", "DA_Elise19", "DA_Yasuo19", "DA_Yone19", "DA_KSante19", "DA_Nasus19"]
ZERI = ["DA_Zeri19", "DA_Vi19", "DA_Rell19", "DA_Amumu19", "DA_Camille19", "DA_Briar19"]   # MetaTFT 的 5 个阵容里没有
TOTAL = 1_000_000


def tactics_comp(units: list[str], count: int, place: float, carries: int = 4, **more: Any) -> dict[str, Any]:
    """tactics.tools 的一组：前 carries 个英雄是主力。"""
    return {
        "comps": [{"units": units, "count": count // 3, "place": place}],
        "carryUnits": [[u, 2.8 if i < carries else 0.4] for i, u in enumerate(units)],
        "count": count, "place": place, "top4": count // 2, "win": count // 8,
        "units": [[u, star, count // 2, place] for u in units for star in (1, 2)],
        "topPlayers": [{"name": "别人的名字"}],
        "dateStats": [["2026-12-21", 0.05, place], ["2026-12-18", 0.05, place]],
    } | more


def guide(title: str, tier: str, units: list[str], main: str = "", index: int = 5, **more: Any) -> dict[str, Any]:
    """TFT Academy 的一篇攻略：前 4 个英雄带两件装备。"""
    return {
        "title": title, "metaTitle": title + " Reroll", "compSlug": "set-19-" + title.lower().replace(" ", "-"), "tier": tier,
        "style": "4-Cost Fast 8", "displayIndex": index, "isPublic": True, "updated": "2026-12-21 15:12:16.436Z",
        "mainChampion": {"apiName": main or units[0], "cost": 4},
        "finalComp": [{"apiName": u, "items": ["DA_InfinityEdge", "DA_LastWhisper"] if i < 4 else []} for i, u in enumerate(units)],
        "tips": [{"stage": "2", "tip": "攻略原文"}],
    } | more


def units_page(patch: str, group: int, units: dict[str, Any] | None = None, traits: dict[str, Any] | None = None, total: int = TOTAL) -> str:
    """tactics.tools 的英雄统计网页：数据在 __NEXT_DATA__ 里。"""

    def rows(table: dict[str, tuple[int, float]] | None) -> dict[str, Any]:
        return {name: {"count": n, "place": avg, "top4": 50.0, "won": 12.5} for name, (n, avg) in (table or {}).items()}

    stats = {"totalEntries": total, "units": rows(units), "traits": rows(traits), "items": []}
    data = {"props": {"pageProps": {"aperture": {"patch": {"_0": 16251}, "rankGroup": group}, "statsData": stats}}}
    return f'<title>TFT Units Stats - Best Units for Set 19 Patch {patch}</title><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


class FakeSites:
    """tactics.tools 和 TFT Academy；down 里的网址返回 503。"""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.patch = "19.2b"
        self.requests: list[httpx.Request] = []
        jinx = tactics_comp(DRAVEN, 50_000, 4.20)
        self.groups = [
            {"full": tactics_comp(THRESH, 60_000, 4.45, levels=[[8, 24_000, 146_880], [9, 36_000, 120_000], [7, 0, 0]],
                                  unitItems=[{"unitId": "DA_Jhin19", "itemId": "DA_InfinityEdge", "count": 45_000}]), "children": []},
            {"full": tactics_comp(ASHE, 30_000, 4.29), "children": []},
            # 大组里两个子组：子组才是阵容
            {"full": tactics_comp(QIYANA, 100_000, 4.9), "children": [tactics_comp(QIYANA, 50_000, 4.13), jinx]},
            {"full": tactics_comp(KAYN, 900, 6.5), "children": None},        # 不到 0.2%，不用来核对
            {"full": tactics_comp(ZERI, 1_200, 5.52), "children": None},
        ]
        self.guides = [
            guide("Jazz Jhin", "B", THRESH),
            guide("Ashe Lulu", "A", ASHE),
            guide("Renegade Reroll", "S", QIYANA),
            guide("Secret Draft", "S", QIYANA, isPublic=False),
            guide("Kaynarina", "C", KAYN),
            guide("Goth Baddie", "B", ZERI, index=1001),
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host in self.down:
            return httpx.Response(503)
        if host == "tactics.tools" and path in ("/units/all", "/units/plat", "/units", "/units/top"):
            return httpx.Response(200, text=units_page(self.patch, ("/units/top", "/units", "/units/plat", "/units/all").index(path)))
        if host == "api.tft.tools" and path.startswith("/team-compositions/") and path.endswith("/16251"):
            return httpx.Response(200, json={"count": TOTAL, "place": 4.5, "groups": self.groups})
        if host == "tftacademy.com" and path == "/api/tierlist/comps" and request.url.params["set"] == "19":
            return httpx.Response(200, json={"guides": self.guides})
        return httpx.Response(404)


@pytest.fixture
def others() -> FakeSites:
    return FakeSites()


@pytest.fixture
def run(fake, others, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "CachingClient", lambda *a, **k: CachingClient(*a, transport=httpx.MockTransport(fake.handler), directory=tmp_path, **k))
    monkeypatch.setattr(check, "SiteClient", lambda **k: sites.SiteClient(transport=httpx.MockTransport(others.handler), directory=tmp_path, **k))

    def _run(*argv: str) -> tuple[int, str, str]:
        code = cli.main(["check", *argv])
        out, err = capsys.readouterr()
        return code, out, err

    return _run


def line_of(out: str, comp_id: str) -> str:
    return next(row for row in out.splitlines() if f"[{comp_id}]" in row)


# ---- 总表 ----

def test_table_puts_the_three_sites_side_by_side(run):
    code, out, err = run()
    assert code == 0 and err == ""
    assert "tactics.tools 19.2b（排位，铂金以上，12-18 到 12-21，1,000,000 个阵容样本）" in out
    assert "TFT Academy（高手排的档，5 篇攻略，最近更新 12-21" in out
    assert "【都看好】2 个：非主流 奇亚娜、主宰 艾希" in out

    qiyana = line_of(out, "431010")
    assert "S4.20  5.0%" in qiyana and "S4.13  5.0%" in qiyana      # 用的是子组的 4.13，不是大组的 4.9
    assert "S   非主流 奇亚娜 [431010]（Renegade Reroll） | 都看好" in qiyana
    thresh = line_of(out, "431004")
    assert "A4.31" in thresh and "+0.28!" in thresh                 # 综合 = 两家平均
    assert "数据好，攻略只排 B；两家数据差 0.28，MetaTFT 给得好" in thresh
    assert "数据好，没有攻略" in line_of(out, "431022")
    assert out.index("[431010]") < out.index("[431004]")            # 综合好的在前


def test_table_lists_what_metatft_does_not_have(run):
    _, out, _ = run()
    # 选取率 0.12% 的小组不单独列，但能给攻略当佐证；没上榜的变体带 *
    assert "TFT Academy B* Goth Baddie" in out and "tactics.tools 平均 5.52，1,200 局" in out
    assert "心之钢 凯隐" not in out                                   # 冷门阵容默认不列
    _, out, _ = run("--all")
    kayn = line_of(out, "431057")
    assert "6.50" not in kayn and "C   心之钢 凯隐" in kayn            # tactics.tools 那组样本太少，不拿来比


def test_json(run):
    _, out, _ = run("--json", "--top", "1")
    data = json.loads(out)
    assert [r["id"] for r in data["rows"]] == ["431010"] and data["problems"] == []
    row = data["rows"][0]
    assert row["tactics"]["avg"] == 4.13 and row["tactics"]["share"] == 0.05 and row["academy"][0]["tier"] == "S"
    assert row["avg"] == pytest.approx((row["metatft"]["avg"] + 4.13) / 2)
    assert [g["title"] for g in data["not_in_metatft"]] == ["Goth Baddie"]


# ---- 一个阵容 ----

def test_one_comp_shows_where_the_sites_differ(run):
    code, out, _ = run("锤石")
    assert code == 0
    assert "MetaTFT        S 4.17" in out and "tactics.tools  A 4.45  top4 50.0%  win 12.5%  pick 6.0%" in out
    assert "https://tftacademy.com/tierlist/comps/set-19-jazz-jhin" in out
    assert "8级 " in out and " / 6.12（" in out and "9级 " in out and " / 3.33（" in out
    assert "tactics.tools：没有 史密奇" in out
    assert "烬：MetaTFT 推荐 无尽之刃 + 最后的轻语 + 舞者纹章；tactics.tools 常带 无尽之刃 75%；攻略 无尽之刃 + 最后的轻语" in out


def test_one_comp_without_level_details_still_works(run):
    code, out, err = run("奇亚娜")                                    # 没有 431010 的详情文件
    assert code == 0 and "都看好" in out and "最后停在各等级" not in out
    assert "MetaTFT 报错" in err


def test_ids_match_even_when_the_case_differs(run):
    _, out, _ = run("德莱文")                                         # tactics.tools 写 DA_KaiSa19，MetaTFT 写 DA_Kaisa19
    assert "相似度 1.00" in out and "tactics.tools：一样" in out


def test_comp_that_only_other_sites_have(run):
    code, out, _ = run("泽丽")
    assert code == 0 and "MetaTFT 没有，别的网站有：" in out and "Goth Baddie" in out
    _, out, _ = run("泽丽", "--json")
    assert [g["title"] for g in json.loads(out)["not_in_metatft"]] == ["Goth Baddie"]
    code, _, err = run("不存在的英雄")
    assert code == 1 and "没有阵容对上" in err


# ---- 网站连不上、换段位、缓存 ----

def test_one_site_down_keeps_the_other(run, others):
    others.down = {"api.tft.tools"}
    code, out, err = run()
    assert code == 0 and "tactics.tools 返回 HTTP 503（api.tft.tools）" in err
    assert "都看好（只有 MetaTFT 一家数据）" in line_of(out, "431010")
    others.down = {"tftacademy.com"}
    code, out, err = run("--fresh")
    assert code == 0 and "TFT Academy 返回 HTTP 503" in err and "S4.13" in line_of(out, "431010")


def test_both_sites_down_is_an_error(run, others):
    others.down = {"tactics.tools", "tftacademy.com"}
    code, out, err = run()
    assert code == 2 and out == "" and "另外两家都连不上" in err


def test_warns_when_the_sites_are_on_different_patches(run, others):
    assert "版本不一样" not in run()[1]
    others.patch = "19.2"
    assert "注意：MetaTFT 是 19.2b，tactics.tools 是 19.2，版本不一样" in run("--fresh")[1]


def test_changed_format_is_reported_not_a_crash(run, others):
    del others.groups[0]["full"]["carryUnits"]
    others.guides[0].pop("finalComp")
    others.guides[1]["finalComp"] = [{"name": "Ashe"}]
    code, _, err = run()
    assert code == 2
    assert "tactics.tools 的数据格式变了" in err and "TFT Academy 的数据格式变了" in err


def test_rank_filter_uses_the_closest_group(run, others):
    _, out, _ = run("--rank", "大师+")
    assert others.requests[1].url.path == "/team-compositions/0/16251"
    assert "tactics.tools 19.2b（排位，大师以上，" in out
    _, out, _ = run("--rank", "王者")
    assert "大师以上（没有单独的“王者”数据，用最接近的）" in out


@pytest.mark.parametrize("text, number", [("铂金+", 3), ("翡翠+", 2), ("钻石+", 1), ("宗师+", 0), ("钻石", 1), ("黄金", 3), ("全部", 3)])
def test_rank_groups(text, number):
    from tft_helper.data import ranks

    assert tactics.rank_group(ranks.parse(text))[0] == number


def test_downloads_are_cached_and_keep_no_names_or_guide_text(run, others, tmp_path):
    run()
    first = len(others.requests)
    run()
    assert len(others.requests) == first == 3
    saved = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("*.json"))
    assert "Renegade Reroll" in saved and "别人的名字" not in saved and "攻略原文" not in saved
    run("--fresh")
    assert len(others.requests) == first * 2
    # 别的网站收到的请求里没有 MetaTFT 的来源，也没有这个项目的名字
    for request in others.requests:
        assert "origin" not in request.headers and "referer" not in request.headers
        assert "tft-helper" not in request.headers["user-agent"]


# ---- 对阵容的规则 ----

def comp(cid: str, units: list[str], share: float, name_ids: tuple[str, ...] = (), avg: float = 4.4, carries: int = 4) -> Comp:
    return Comp(cid, cid, "A", avg, 0.5, 0.1, share, int(share * TOTAL), tuple(units), carries=tuple(units[:carries]), name_ids=name_ids)


def stat(units: list[str], share: float, avg: float = 4.4) -> tactics.StatComp:
    return tactics.StatComp(tuple(units), tuple(units[:4]), avg, 0.5, 0.1, share, int(share * TOTAL), {}, (), {})


def article(title: str, units: list[str], tier: str = "B", main: str = "", listed: bool = True) -> sites.Guide:
    return sites.Guide(title, "", tier, "", listed, tuple(units), tuple(units[:4]), main, {}, "", "")


def test_similarity_counts_carries_more():
    base = comp("a", ASHE, 0.05)
    assert check.similarity(base, comp("b", list(reversed(ASHE)), 0.05, carries=8)) == 1
    other_carry = check.similarity(base, comp("c", ["DA_Zeri19", *ASHE[1:]], 0.05))
    other_filler = check.similarity(base, comp("d", [*ASHE[:-1], "DA_Zeri19"], 0.05))
    assert other_carry < other_filler < 1
    assert check.similarity(comp("e", [], 0.05), comp("f", [], 0.05)) == 0


def test_big_group_goes_to_the_big_comp():
    """选取率 0.2% 的变体和大组一模一样时，大组还是归选取率 5% 的那个阵容。"""
    main, variant = comp("main", [*ASHE[:-1], "DA_Lux19"], 0.05), comp("variant", ASHE, 0.002)
    big, small = stat(ASHE, 0.06), stat(ASHE, 0.001)
    assert check.pair_stats([variant, main], [small, big]) == {"main": big}


def test_guide_goes_to_the_comp_named_after_its_main_champion():
    aphelios = comp("aphelios", ASHE, 0.05, ("DA_Ashe19",))
    sett = comp("sett", ASHE, 0.002, ("DA_Taric19",))
    paired, alone = check.pair_guides([aphelios, sett], [
        article("Hero", ASHE, "X", main="DA_Taric19"),
        article("Reroll", ASHE, "X", main="DA_Ashe19"),
        article("Variant", ASHE, "C", main="DA_Ashe19", listed=False),
        article("Main", ASHE, "A", main="DA_Ashe19"),
        article("Other", ZERI),
    ])
    assert [g.title for g in paired["sett"]] == ["Hero"]
    assert [g.title for g in paired["aphelios"]] == ["Main", "Variant", "Reroll"]   # X 档放最后，没上榜的在后
    assert [g.title for g in alone] == ["Other"]


def test_small_samples_do_not_count_as_disagreement():
    row = check.Row(comp("a", ASHE, 0.05, avg=4.2), stat(ASHE, 0.05, avg=4.5))
    assert row.disagree and "MetaTFT 给得好" in row.verdict
    few = check.Row(comp("a", ASHE, 0.0003, avg=4.2), stat(ASHE, 0.0003, avg=4.5))   # 各 300 局，误差就有 0.19
    assert not few.disagree and few.gap == pytest.approx(0.3)


@pytest.mark.parametrize("avg, tier, text", [
    (4.3, "S", "都看好"), (4.3, "B", "数据好，攻略只排 B"), (4.7, "A", "攻略看好，数据一般"), (4.7, "C", "都不算强"),
    (4.3, "X", "攻略说要有特定的海克斯或装备才玩"), (4.3, None, "数据好，没有攻略"), (4.7, None, "数据一般，没有攻略"),
])
def test_verdicts(avg, tier, text):
    row = check.Row(comp("a", ASHE, 0.05, avg=avg), stat(ASHE, 0.05, avg=avg), [article("G", ASHE, tier)] if tier else [])
    assert row.verdict == text


def test_summons_are_not_champions(snap):
    """TFT Academy 的阵容里列了砂槌之类的召唤物，MetaTFT 不列；不去掉会把相似度拉低。"""
    with_summon = dataclasses.replace(snap, units=snap.units | {"TFT19_Maracas": Unit("TFT19_Maracas", "砂槌", 0)})
    found = sites.parse_academy(sites.trim_academy({"guides": [guide("Ashe Lulu", "A", [*ASHE, "TFT19_Maracas"])]}), with_summon)
    assert found[0].units == tuple(ASHE)
