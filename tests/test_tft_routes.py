"""“选路”（开发者功能）：算法、命令行、小窗里的那一页。

阵容用 tests/fixtures/metatft 里的四个，详情见 tft_fake.py 的 details。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

from tft_fake import ASHE, DRAVEN, QIYANA, THRESH, details, fake, planner, snap  # noqa: E402,F401  （fixture）
from tft_helper.data.metatft import MetaTftError  # noqa: E402
from tft_helper.data.pairs import Around, Pairs, PairSet  # noqa: E402
from tft_helper.data.tactics import SiteError  # noqa: E402
from tft_helper.dev import routes, routes_load  # noqa: E402
from tft_helper.dev.routes import KINDS, Advice, Hand, Planner, hit_chance  # noqa: E402
from tft_helper.kit import cli  # noqa: E402
from tft_helper.kit.cache import CachingClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def name(snap) -> dict[str, str]:
    """名字 → id（散件、成装、英雄）。"""
    out = {i.name: i.id for i in snap.items.values() if i.kind in ("component", "craftable")}
    return out | {u.name: u.id for u in snap.units.values() if u.id.startswith("DA_")}


# ---- 追到的概率 --------------------------------------------------------------


def test_chance_of_one_card_matches_the_formula():
    share = 0.30 * 10 / (13 * 10 * 0.85 + 10)      # 8 级，每格出四费的概率 × 这张牌在剩下四费里占多少；别的 12 种，加上平时另外解锁的一种
    assert hit_chance(8, 4, 1, 3, 0, 0.0) == pytest.approx(1 - (1 - share) ** 15)


def test_chance_grows_with_copies_and_shrinks_with_rivals():
    alone = [hit_chance(6, 2, 9, 50, have, 0.0) for have in range(10)]
    assert alone == sorted(alone) and alone[9] == 1.0 and alone[0] < 0.5
    crowded = [hit_chance(6, 2, 9, 50, 5, n * 6.0) for n in range(4)]
    assert crowded == sorted(crowded, reverse=True) and crowded[3] < 0.01
    assert hit_chance(7, 3, 9, 55, 3, 12.0) == 0.0          # 牌池里剩的不够 9 张


def test_every_unlocked_champion_makes_the_others_rarer(planner):
    """解锁一种，牌池里同费的就多一种；平时那几种里不算要解锁的，所以追的那张自己要解锁时，别的多一种。"""
    free, locked = "DA_Qiyana19", "DA_Ashe19"
    assert not planner.snap.units[free].unlockable and planner.snap.units[locked].unlockable
    assert [planner.others(free, n) for n in (0, 1, 3)] == [KINDS[2] - 1, KINDS[2], KINDS[2] + 2] and planner.others(locked, 0) == KINDS[2]
    assert planner.others(free) == planner.others(free, 1)                  # 没写按平时另外解锁一种
    chances = [hit_chance(6, 2, 9, 50, 5, 6.0, planner.others(free, n)) for n in range(4)]
    assert chances == sorted(chances, reverse=True) and chances[1] == hit_chance(6, 2, 9, 50, 5, 6.0) and chances[0] > chances[3] + 0.05


# ---- 从阵容详情里取数 ----------------------------------------------------------


def test_real_details_give_the_known_style(planner, snap):
    assert planner.level(snap.comp(THRESH)) == 8 and planner.level(snap.comp(ASHE)) == 6
    assert planner.level(snap.comp(QIYANA)) == 6 and planner.level(snap.comp(DRAVEN)) == 7
    carry = planner.carry(snap.comp(ASHE))
    assert (carry.unit, carry.cost, carry.need) == ("DA_Ashe19", 2, 9) and carry.hit < carry.miss
    assert planner.carry(snap.comp(THRESH)).need == 3
    assert all(k.weight >= n.weight for c in planner.comps for k, n in zip(planner.keys(c), planner.keys(c)[1:]))


def test_comps_without_details_are_left_out(snap, details):
    planner = Planner(snap, {ASHE: details[ASHE], THRESH: {"error": "Please request details for a single comp"}})
    assert [c.id for c in planner.comps] == [ASHE]


def test_clashes_are_scaled_to_the_measured_ones(planner, snap):
    draven = snap.comp(DRAVEN)
    assert planner.rival_cost(draven, draven) * planner.scale[7] == pytest.approx(0.6)
    assert planner.overlap(draven, draven) > 0.6 and planner.overlap(draven, snap.comp(QIYANA)) == 0.0


# ---- 排路 ----------------------------------------------------------------------


def hand(name, *items: str, **kwargs) -> Hand:
    return Hand(built={name[i]: 1 for i in items}, **kwargs)


def names(advice) -> list[str]:
    return [r.comp.id for r in advice.routes]


def test_only_comps_that_use_the_items_are_routes(planner, name):
    advice = planner.advise(hand(name, "无尽之刃", "最后的轻语"))
    assert set(names(advice)) == {THRESH, ASHE, DRAVEN}          # 奇亚娜很少出这两件
    assert all(a.place <= b.place for a, b in zip(advice.routes, advice.routes[1:]))
    assert all(r.cards == r.crowd == 0 for r in advice.routes)   # 没写手牌和同行：就是平时的名次
    assert {k.unit for k in advice.units} >= {"DA_Ashe19", "DA_Draven19", "DA_Jhin19"}


def test_more_items_do_not_close_every_route(planner, name):
    """4-2 手里常有八九件：后几件本来就只有三四成的人出，纹章和神器哪个阵容都出得少，不能因为这些就说哪条路都接不上。"""
    many = ("无尽之刃", "最后的轻语", "死亡之刃", "朔极之矛", "蓝霸符", "窃贼手套")
    rare = {i.id: 1 for i in planner.snap.items.values() if i.kind in ("emblem", "artifact")}
    assert len(rare) >= 3
    advice = planner.advise(Hand(built={name[i]: 1 for i in many} | rare))
    assert set(names(advice)) >= {THRESH, ASHE} and QIYANA not in names(advice)
    ashe = next(r for r in advice.routes if r.comp.id == ASHE)
    assert sum(rate for _, rate in ashe.items) / len(ashe.items) < .65 < ashe.fit           # 平均出场率不到 65%，可是他最想要的就是这几件
    assert {i for i, _ in ashe.items} == {name[i] for i in many}

    shiny = planner.items(planner.snap.comp(ASHE), Hand(built={"DA_InfinityEdgeRadiant": 1, name["无尽之刃"]: 1}))
    assert [i for i, _ in shiny] == [name["无尽之刃"]]                                         # 光明版算普通的


def test_routes_far_less_suited_than_the_best_are_left_out(planner, name):
    """都过了线，但是比最合适的差两成以上的不列。"""
    comps = {r.comp.id: r.fit for r in planner.advise(hand(name, "无尽之刃", "最后的轻语", "朔极之矛", "死亡之刃")).routes}
    best = max(comps.values())
    assert best > .9 and all(best - fit <= routes.NEAR_FIT and fit >= routes.MIN_FIT for fit in comps.values())
    draven = planner.snap.comp(DRAVEN)
    assert planner.fit(draven, planner.items(draven, hand(name, "无尽之刃"))) == 1.0 and planner.fit(draven, ()) == 0.0


def test_a_route_is_locked_only_when_its_round_comes(planner, name):
    early = hand(name, "无尽之刃", copies={name["德莱文"]: 7}, rivals={name["德莱文"]: 0}, now=(3, 2))
    advice = planner.advise(early)
    assert advice.pick.comp.id == DRAVEN and advice.lock is None
    assert "3-5 再定" in planner.headline(advice, early)
    advice = planner.advise(replace(early, now=(3, 5)))
    assert advice.lock.comp.id == DRAVEN and "3-5 到了，锁" in planner.headline(advice, replace(early, now=(3, 5)))
    assert ASHE not in names(advice)                              # 3-3 以后再转二费赌狗就晚了


def test_too_few_copies_or_a_rival_make_it_switch(planner, name):
    draven = name["德莱文"]
    good = planner.advise(hand(name, "无尽之刃", copies={draven: 6}, rivals={draven: 0}, now=(3, 5)))
    few = planner.advise(hand(name, "无尽之刃", copies={draven: 1}, rivals={draven: 0}, now=(3, 5)))
    crowded = planner.advise(hand(name, "无尽之刃", copies={draven: 4}, rivals={draven: 2}, now=(3, 5)))
    assert good.pick.comp.id == DRAVEN and good.pick.crowd < 0
    assert few.pick.comp.id == THRESH and next(r for r in few.routes if r.comp.id == DRAVEN).cards > 0.5
    assert crowded.pick.comp.id == THRESH and next(r for r in crowded.routes if r.comp.id == DRAVEN).crowd > 0.3


@pytest.mark.parametrize(("copies", "rivals", "why"), [(4, 3, "有人抢"), (0, 0, "牌不够")])
def test_nothing_is_locked_when_every_route_is_bad(planner, name, copies, rivals, why):
    draven = name["德莱文"]
    now = hand(name, "无尽之刃", copies={draven: copies}, rivals={draven: rivals}, now=(3, 5))
    bad = next(r for r in planner.advise(now).routes if r.comp.id == DRAVEN)
    only = Advice((bad,), bad, ())                                # 能接这些装备的只剩这一条
    assert bad.place > routes.MAX_AVG and only.lock is None and not only.worth
    text = planner.headline(only, now)
    assert "都不划算" in text and why in text and "先别锁，可以改看 古典乐 锤石" in text
    early = Advice((bad,), replace(bad, ready=False), ())         # 还没到定阵的回合，不用说先别锁
    assert "都不划算" in planner.headline(early, now) and "先别锁" not in planner.headline(early, now)


def test_one_more_copy_is_expected_before_the_roll(planner, name):
    draven = name["德莱文"]
    before, after = (planner.advise(hand(name, "无尽之刃", copies={draven: 3}, now=now)) for now in ((3, 2), (3, 5)))
    have = [next(k.have for r in a.routes for k in r.keys if k.key.unit == draven) for a in (before, after)]
    assert have == [4, 3]
    # 四费要到 8 级才找得到：没提到就按平时有 1 张
    assert next(k.have for r in after.routes for k in r.keys if k.key.unit == "DA_Jhin19") == 1


def test_a_reroll_already_under_way_stays_listed(planner, name):
    late = hand(name, "无尽之刃", copies={"DA_Ashe19": 5}, now=(4, 2))
    assert ASHE in names(planner.advise(late))
    assert ASHE not in names(planner.advise(replace(late, copies={"DA_Ashe19": 2})))
    # 手里牌最多的那条不划算时也列出来，看得到为什么
    crowded = replace(late, rivals={"DA_Ashe19": 3})
    short = planner.advise(crowded, 2)
    assert set(names(short)) == {THRESH, ASHE} and short.pick.comp.id == THRESH


def test_components_count_when_they_make_a_key_item(planner, name, snap):
    edge = snap.items[name["无尽之刃"]].composition
    advice = planner.advise(Hand(parts={c: edge.count(c) for c in edge}))
    assert set(names(advice)) == {THRESH, ASHE, DRAVEN}
    assert all([i for i, _ in r.items] == [name["无尽之刃"]] for r in advice.routes)


def test_nothing_to_go_on(planner, name, snap):
    empty = Hand()
    assert planner.headline(planner.advise(empty), empty).startswith("先写上手里的装备")
    generic = Hand(built={next(iter(planner.generic)): 1})
    assert "通用装备" in planner.headline(planner.advise(generic), generic)
    odd = Hand(built={next(i.id for i in snap.items.values() if i.kind == "craftable" and i.id not in planner.generic
                           and all(s.items[i.id] < 0.3 for s in planner.stats.values())): 1})
    assert "没有强阵容接得上" in planner.headline(planner.advise(odd), odd)


def test_a_carry_still_locked_when_its_round_comes_is_not_a_route(planner, name):
    """锤石要先攒够沉醉的时间：4-2 还没解锁，商店里就不会有，搜也搜不到；4-2 以前还来得及，照样列。艾希的条件当回合就能凑。"""
    now = hand(name, "无尽之刃", now=(4, 2))
    advice = planner.advise(replace(now, sealed=frozenset({name["锤石"]})))
    assert planner.advise(now).pick.comp.id == THRESH and THRESH not in names(advice) and [c.id for c in advice.sealed] == [THRESH]
    assert THRESH not in [c.id for c in planner.fallbacks(replace(advice, pick=planner.advise(hand(name, "无尽之刃", now=(3, 5))).routes[-1]), 9)]
    early = planner.advise(replace(now, now=(3, 5), sealed=frozenset({name["锤石"]})))
    assert THRESH in names(early) and early.sealed == ()
    assert planner.slow(name["锤石"]) and not planner.slow("DA_Ashe19")
    ashe = planner.advise(hand(name, "无尽之刃", copies={"DA_Ashe19": 5}, now=(3, 2)))
    assert ASHE in names(planner.advise(replace(hand(name, "无尽之刃", copies={"DA_Ashe19": 5}, now=(3, 2)), sealed=frozenset({"DA_Ashe19"}))))
    assert ASHE in names(ashe)


def test_doubted_comps_are_named_but_not_listed(snap, details, name):
    planner = Planner(snap, details, {DRAVEN: 0.8, THRESH: 0.1, ASHE: -0.1})
    advice = planner.advise(hand(name, "无尽之刃"))
    assert DRAVEN not in names(advice) and [c.id for c in advice.doubted] == [DRAVEN]
    assert DRAVEN not in [c.id for _, c in planner.switch_to(snap.comp(ASHE))]
    assert [c.id for _, c in routes.strong_comps(planner)] == [ASHE, THRESH]


def test_switching_goes_to_later_comps_with_other_keys(planner, snap, name):
    ashe = snap.comp(ASHE)
    assert {c.id for _, c in planner.switch_to(ashe)} == {THRESH, QIYANA, DRAVEN}
    assert [c.id for _, c in planner.switch_to(snap.comp(THRESH))] == []     # 前期的都来不及了
    advice = planner.advise(hand(name, "无尽之刃", "最后的轻语"))
    assert all(c is not advice.pick.comp for c in planner.fallbacks(advice))


def test_start_copies_grow_with_rivals(planner, snap):
    key, counts = planner.start_copies(snap.comp(ASHE))
    assert key.unit == "DA_Ashe19" and counts[0] < counts[1] < counts[2] < 9


# ---- 命令行 --------------------------------------------------------------------


@pytest.fixture
def run(fake, details, tmp_path, monkeypatch, capsys):
    fake.files |= {f"comp_details_{k}": v for k, v in details.items()}
    monkeypatch.setattr(cli, "CachingClient", lambda *a, **k: CachingClient(
        *a, transport=httpx.MockTransport(fake.handler), directory=tmp_path, **k))
    monkeypatch.setattr(routes_load, "place_gaps", lambda snap, fresh=False: {ASHE: 0.0, THRESH: 0.1, DRAVEN: 0.2})

    def call(*argv: str) -> tuple[int, str, str]:
        code = cli.main(["route", *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    return call


def test_command_line_old_routes(run):
    """原来的选路留着对照。"""
    code, out, _ = run("无尽", "--have", "德莱文=7", "--rival", "德莱文=0", "--round", "3-5", "--old")
    assert code == 0 and "锁 花式射手 德莱文" in out and "德莱文 7/0→" in out
    assert "｜锤石 要先解锁，得攒几回合：敌人因【古典乐】" in out and "烬 要先解锁" not in out           # 没解锁就搜不到，锁之前要看一眼
    code, out, _ = run("无尽之刃", "--json", "--top", "1", "--old")
    assert code == 0 and '"picked": true' in out
    code, out, _ = run("暴风大剑", "拳套", "--old")
    assert code == 0 and "无尽之刃 合适 " in out


def test_command_line_follows_the_board(run):
    """打工的人指着哪条路，装备只加分。二阶段手里的纹章把它那条提到最前。"""
    early = ["--on", "卡特琳娜", "内瑟斯", "烈娜塔", "莎弥拉", "奎桑提"]
    code, out, _ = run("无尽", *early, "--round", "2-5")
    assert code == 0 and "先照 古典乐 锤石 走，3-5 起认真搭架子。" in out and "，过渡 +" in out and "，手里 2 个留到最后（奎桑提、内瑟斯），" in out
    code, out, _ = run("非主流纹章", *early, "--round", "2-3", "--json")
    first, second, *_ = json.loads(out)["routes"]
    assert code == 0 and first["picked"] and first["name"] == "非主流 奇亚娜" and first["clues"]["海克斯和纹章"] == 1
    assert second["name"] == "古典乐 锤石" and second["score"] > first["score"]
    crowded = ["--round", "2-5", "--have", "艾希=5", "--on", "艾希", "安妮", "璐璐", "塔里克", "吉格斯", "--rival"]
    code, out, _ = run(*crowded, "艾希=2")
    assert code == 0 and "手里的东西最指着 主宰 艾希，可是有人抢，预计只有第 " in out
    code, out, _ = run(*crowded, "艾希=6")
    assert code == 0 and "主宰 艾希" not in out.split("要换路")[0]
    code, out, _ = run("--have", "德莱文=7", "--round", "3-5")
    assert code == 0 and "照 花式射手 德莱文 搭" in out and "这个等级常上 " in out


def test_command_line_reference_tables(run):
    code, out, _ = run("--cards")
    assert code == 0 and "主宰 艾希（6 级大搜，3-2 定）" in out and "艾希起步：没人抢" in out and "走不成换" in out
    code, out, _ = run("--odds")
    assert code == 0 and "四费两星" in out
    code, out, _ = run("--check")
    assert code == 0 and "校准系数" in out


def test_command_line_mistakes_are_explained(run):
    for argv, words in (((), "写上手里的装备"), (("没这件",), "找不到"), (("无尽", "--have", "德莱文"), "英雄=几"),
                        (("无尽", "--round", "三阶段"), "阶段-回合"), (("之",), "可能是")):
        code, _, err = run(*argv)
        assert code == 1 and words in err, argv


def test_other_site_being_down_is_only_a_note(run, monkeypatch):
    def down(snap, fresh=False):
        raise SiteError("连不上 tactics.tools")

    monkeypatch.setattr(routes_load, "place_gaps", down)
    code, out, err = run("无尽")
    assert code == 0 and "没和 tactics.tools 核对" in err and "→ " in out


def test_pair_data_is_renewed_when_it_is_old(planner, monkeypatch):
    """谁和谁搭：两天内取过的接着用；旧了、没有就去取一份，别的都不动；没取到还用原来的。"""
    asked, ready = [], Pairs(PairSet("编的", made=time.time(), units={"谁": Around((1000, 4.5))}))
    monkeypatch.setattr(routes_load, "fetch_pairs", lambda snap, early: asked.append(early) or (ready, []))
    renewed = routes_load.renew_pairs(planner)
    assert asked == [False] and renewed.pairs is ready and renewed is not planner and not planner.pairs and renewed.comps is planner.comps
    assert routes_load.renew_pairs(renewed) is None and len(asked) == 1
    monkeypatch.setattr(routes_load, "fetch_pairs", lambda snap, early: (Pairs(), ["连不上 tactics.tools"]))
    assert routes_load.renew_pairs(planner) is None


def test_command_line_needs_no_gui_and_the_public_part_no_dev_code():
    code = (
        "import sys; sys.modules['PySide6'] = None\n"
        "import tft_helper.kit.cli\n"
        "assert not [m for m in sys.modules if m.startswith('tft_helper.dev')]\n"
        "import tft_helper.dev.routes_cli\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, env=os.environ | {"PYTHONPATH": str(ROOT / "src")})


# ---- 小窗里的那一页 --------------------------------------------------------------

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(qapp, snap, planner):
    pytest.importorskip("cv2", reason="没装 OpenCV", exc_type=ImportError)
    from tft_helper.dev.features import DevFeatures
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    window = Overlay(DataStore(), on_quit=lambda: None)
    window.dev = DevFeatures(window)
    page = window.dev.routes
    page._load, page._renew = lambda client, snap, progress=None: (planner, ""), lambda planner: None
    yield window
    window.dev.close()
    window.close()


def wait_for(qapp, done) -> None:
    deadline = time.time() + 10
    while not done() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert done()


def test_the_public_window_has_four_pages(qapp):
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    window = Overlay(DataStore(), on_quit=lambda: None)
    assert [b.text() for b in window.tab_buttons] == ["阵容", "装备", "海克斯", "目标"]
    window.close()


def unit(names: str) -> list[str]:
    return [f"DA_{n}19" for n in names.split()]


def test_page_follows_the_hand(qapp, window, snap, name):
    """点了手里有谁、装备，就照新选路排；点的时候格子不挪位置。"""
    page = window.dev.routes
    assert window.tab_buttons[4].text() == "选路"
    window.show()
    window.show_tab(4)
    assert "还没下载好" in page.text()
    window.store.loaded.emit(snap)
    wait_for(qapp, lambda: page.planner is not None)
    assert "先写上手里有谁" in page.text() and not page.cards and page.crowd_box.isHidden()
    order = [t.unit_id for t in page.tiles]
    early = unit("Katarina Nasus RenataGlasc Samira KSante")
    for u in early[:4]:
        page._step_copies(u, 1)
    assert [t.unit_id for t in page.tiles] == order and page.hand().copies == dict.fromkeys(early[:4], 1)
    assert early[4] not in order                                                    # 这个等级不常见的，按“全部英雄”才有；点过的一直列着
    page.everything.click()
    assert len(page.tiles) > len(order)
    page._step_copies(early[4], 1)
    page.everything.click()
    assert {t.unit_id for t in page.tiles} == {*order, early[4]}
    assert page.advice.pick.comp.id == THRESH and "先照它走，3-5 起认真搭" in page.cards[0].label.text() and "备选" in page.cards[1].label.text()
    assert "手里 2 个留到最后（奎桑提、内瑟斯）" in page.text() and "追到的概率" in page.text() and "锤石 要先解锁，得攒几回合：敌人因【古典乐】" in page.text()
    assert set(page.cards[0].fillers) & set(early) and "4 级常上" in page.text()
    page.rounds.button(2).click()
    assert page.now == (3, 5) and "照它搭" in page.cards[0].label.text() and "6 级常上" in page.text()
    window.items_page.set_counts({}, {name["无尽之刃"]: 1})
    assert [i for i, _ in page.advice.pick.items] == [name["无尽之刃"]]
    assert next(t for t in page.tiles if t.unit_id == early[0]).copies == 1
    page._step_copies(early[0], -1)
    assert early[0] not in page.hand().copies
    page.clear.click()
    assert page.hand().copies is None and page.hand().rivals == {} and page.cards          # 装备在“装备”页清


def test_page_counts_rivals(qapp, window, snap):
    """几家在抢：点最下面那一排。"""
    page = window.dev.routes
    window.store.loaded.emit(snap)
    window.show()
    window.show_tab(4)
    wait_for(qapp, lambda: page.planner is not None)
    page._step_copies("DA_Ashe19", 1)
    crowd = lambda: next(b for b in page.crowds if b.unit == "DA_Ashe19")  # noqa: E731
    assert crowd().text().startswith("艾希 约 ") and not crowd().isChecked()
    crowd().stepped.emit("DA_Ashe19", 1)
    assert crowd().text() == "艾希 1 家" and "同行让它差" in page.text()
    for _ in range(5):
        crowd().stepped.emit("DA_Ashe19", 1)
    assert crowd().text() == "艾希 6 家" and page.hand().rivals == {"DA_Ashe19": 6}
    assert ASHE not in [r.comp.id for r in page.advice.routes]                 # 抢的人太多，这条不列了；点过的按钮还在，改得回来


def test_page_takes_the_chosen_augments(qapp, window, snap):
    """局内刚认出来的三张列成按钮，点选了的那张；也能搜名字。二阶段的指路海克斯把它那条提到最前。"""
    from tft_helper.vision.screen import Rect
    from tft_helper.vision.watcher import AugmentView, SeenCard

    page, picker = window.dev.routes, window.dev.routes.picker
    window.store.loaded.emit(snap)
    window.show()
    window.show_tab(4)
    wait_for(qapp, lambda: page.planner is not None)
    three = list(snap.augments.values())[:3]
    box = Rect(0, 0, 10, 10)
    window.set_live(AugmentView(Rect(0, 0, 1920, 1080), tuple(SeenCard(a, box, 1.0, a.name) for a in three)))
    window.set_live(AugmentView())                                                    # 选完卡片就收起来了，按钮还留着
    assert [b.text() for b in picker.buttons] == [f"+ {a.name}" for a in three]
    picker.buttons[1].click()
    assert page.hand().augments == {three[1].id} and [b.text() for b in picker.buttons] == [f"{three[1].name} ×"]
    picker.search.setText(three[2].name)
    next(b for b in picker.buttons if b.text() == f"+ {three[2].name}").click()
    assert picker.picked == [three[1].id, three[2].id] and not picker.search.text()
    picker.buttons[0].click()
    assert picker.picked == [three[2].id]
    pointer = next(a for a, toward in page._points.items() if a in snap.augments and set(toward) & set(snap.comp(QIYANA).name_ids))
    picker.picked = [pointer]
    page.refresh()
    assert page.hand().led and page.cards[0].key == QIYANA and "海克斯、纹章指着它" in page.cards[0].why.text()
    page.clear.click()
    assert not picker.picked and not picker.buttons and picker.box.isHidden()


def test_page_buttons_lead_to_the_other_pages(qapp, window, snap, name):
    page = window.dev.routes
    window.store.loaded.emit(snap)
    window.show()
    window.show_tab(4)
    window.items_page.set_counts({}, {name["无尽之刃"]: 1})
    wait_for(qapp, lambda: bool(page.cards))
    page.cards[0].clicked.emit(page.cards[0].key)
    assert window.pages.currentIndex() == 0
    window.show_tab(4)
    page.edit.click()
    assert window.pages.currentIndex() == 1


def test_page_says_why_it_failed_and_can_retry(qapp, window, snap, planner):
    page = window.dev.routes

    def broken(client, snap, progress=None):
        raise MetaTftError("连不上 MetaTFT")

    works, page._load = page._load, broken
    window.store.loaded.emit(snap)
    window.show()
    window.show_tab(4)
    wait_for(qapp, lambda: not page.retry.isHidden())
    assert "连不上 MetaTFT" in page.text()
    page._load = works
    page.retry.click()
    wait_for(qapp, lambda: page.planner is planner)


def test_mouse_buttons_add_and_remove(qapp, snap):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from tft_helper.dev.routes_page import HandTile, RivalButton
    from tft_helper.ui.icons import IconCache

    for widget in (HandTile(IconCache(), snap, "DA_Ashe19"), RivalButton("艾希", "DA_Ashe19", None, 1.2)):
        got = []
        widget.stepped.connect(lambda unit, delta, got=got: got.append((unit, delta)))
        widget.show()
        for button, spot in ((Qt.MouseButton.LeftButton, QPoint(5, 5)), (Qt.MouseButton.RightButton, QPoint(5, 5)), (Qt.MouseButton.LeftButton, QPoint(-9, 5))):
            QTest.mouseClick(widget, button, pos=spot)
        assert got == [("DA_Ashe19", 1), ("DA_Ashe19", -1)]                                # 按下以后拖出去再松开的不算
        widget.close()


def test_clicking_steps_through_unset():
    from tft_helper.dev.routes_page import step

    assert step(None, 1, 9) == 1 and step(None, -1, 9) == 0
    assert step(0, -1, 9) is None and step(9, 1, 9) == 9 and step(3, -1, 9) == 2
