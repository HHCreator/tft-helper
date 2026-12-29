"""一局切在两个录像里：把后半局接到前一个后面。读数是编的，画面是画的，不联网。"""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from test_vod_digest import played
from test_vod_game import Log
from vod_fake import table, zh  # noqa: F401 — fixture
from tft_fake import details, planner, snap  # noqa: F401 — fixture
from tft_helper.vod import cli
from tft_helper.vod import digest as D
from tft_helper.vod import tape as T
from tft_helper.vod.game import build
from tft_helper.vod.hud import Frame
from tft_helper.vod.reader import VERSION, Reading

SHOWN = ("bar", "stage", "level", "health", "gold", "shop", "items", "augments", "traits", "units")     # 一打开录像就看得到的


def cut(rows, end, at, lost=30.0):
    """在 at 秒换了一个文件，中间少录 lost 秒。返回前后两个文件的 (读数, 多长)。"""
    first = [r for r in rows if r.t < at]
    now = {r.kind: r.value for r in rows if r.kind in SHOWN and r.t <= at + lost}
    rest = [Reading(round(r.t - at - lost, 2), r.kind, r.value) for r in rows if r.t > at + lost]
    return (first, at), ([*(Reading(0.0, k, now[k]) for k in SHOWN if k in now), *rest], end - at - lost)


def tape(part, name="P1.mp4", **meta):
    rows, end = part
    return T.Tape(Path(name), list(rows), {"end": end, "bar": 0.7, **meta})


@pytest.fixture()
def whole(zh, table):
    """一整局：3-2 选了海克斯，4-2 搜了两次、卖了一张。"""
    rows, end = played(zh, table)
    log = Log(zh, table)(0, augments=[["DA_ClearMind"]])
    log.shop(290, "Sett Kennen Taric Annie Olaf", 48).shop(294, "Ashe Lulu Lux Vi Zac", 46)(300, gold=49)
    return sorted([*rows, *log.rows], key=lambda r: r.t), end


def test_a_game_cut_in_two_is_put_back_together(whole, zh, table):
    """在 4-3 换的文件：接起来以后，名次、回合、搜牌、卖牌都和没切过一样，后一个文件里什么也不剩。"""
    rows, end = whole
    a, b = (tape(p, n) for p, n in zip(cut(rows, end, 325.0), ("P1.mp4", "P2.mp4")))
    assert T.join(a, b) and b.readings == [] and a.paths == [Path("P1.mp4"), Path("P2.mp4")]
    assert a.more == [(326.0, b)] and a.end == round(326 + end - 355, 2)
    (one,), (two,) = build(rows, zh, table, end), build(a.readings, zh, table, a.end)
    assert [r.stage for r in two.rounds] == [r.stage for r in one.rounds] and two.over and two.place == one.place == 2
    assert [(r.stage, r.rolls, [x.gold for x in r.sales], [e.unit for e in r.bought]) for r in two.rounds] == [
        (r.stage, r.rolls, [x.gold for x in r.sales], [e.unit for e in r.bought]) for r in one.rounds]
    assert sum(r.rolls for r in two.rounds) == 2 and sum(len(r.sales) for r in two.rounds) == 1 and two.augments == one.augments
    assert not D.digest(two, zh).half


def test_the_next_game_stays_in_its_own_file(whole, zh, table):
    """后一个文件里还有下一局：只挪走那半局。"""
    rows, end = whole
    first, (rest, left) = cut(rows, end, 325.0)
    nxt = [Reading(r.t + left + 60, r.kind, r.value) for r in Log(zh, table)(0, stage="1-1", bar=True, level=1, health=[100, 1])(40, stage="1-2").rows]
    a, b = tape(first), tape(([*rest, *nxt], left + 160), "P2.mp4")
    assert T.join(a, b)
    assert [g.rounds[-1].stage for g in build(a.readings, zh, table, a.end)] == ["5-1"]
    (game,) = build(b.readings, zh, table, b.end)
    assert [r.stage for r in game.rounds] == ["1-1", "1-2"] and not game.over and D.digest(game, zh).half


@pytest.mark.parametrize(("change", "same"), [
    ({}, True),
    ({"augments": [["DA_BeltSmith1"], ["DA_TheTraitTree"]]}, False),          # 海克斯一个都对不上
    ({"augments": [["DA_ClearMind", "DA_X"], ["DA_TheTraitTree"]]}, True),    # 后来又选了一个
    ({"augments": None}, True),                                               # 没看清海克斯：等级、血量接得上
    ({"augments": None, "level": 10}, True),                                  # “时间跳跃”一次能升好几级
    ({"augments": None, "health": [99, 1]}, False),                           # 血量不会变多
    ({"augments": None, "level": 5}, False),
    ({"stage": "2-1"}, False), ({"stage": "6-1"}, False),                     # 倒退了、差得太多
])
def test_only_the_same_game_is_joined(whole, change, same):
    rows, end = whole
    (first, at), (rest, left) = cut(rows, end, 325.0)
    kept = [r for r in rest if r.kind not in change or r.t > 0 and r.kind == "stage" and change["stage"] < r.value]
    a, b = tape((first, at)), tape(([*(Reading(0.0, k, v) for k, v in change.items() if v is not None), *kept], left), "P2.mp4")
    before = len(b.readings)
    assert T.join(a, b) == same and (same or (len(b.readings), a.more) == (before, []))


def test_an_augment_seen_in_the_grass_does_not_keep_them_apart(whole):
    """还没选海克斯时草地上认错的那个，不拿来和后一个文件里的比。"""
    (first, at), rest = cut(*whole, 325.0)
    first = sorted([*(r for r in first if r.kind != "augments"), Reading(0.0, "augments", [[], ["DA_X"]]),
                    Reading(20.0, "augments", [["DA_ClearMind"]])], key=lambda r: r.t)
    assert T.join(tape((first, at)), tape(rest, "P2.mp4"))


def test_a_finished_game_is_not_continued(whole):
    rows, end = whole
    (first, at), rest = cut(rows, end, 325.0)
    assert not T.join(tape((rows, end)), tape(rest)) and not T.join(tape(([], 100.0)), tape(rest)) and not T.join(tape((first, at)), tape(([], 9.0)))


def test_only_files_in_one_folder_are_one_stream(whole):
    """几位选手的文件夹一起给时，前一位最后没打完的那局，不会接上后一位开头的半局。"""
    first, rest = cut(*whole, 325.0)
    assert not T.join(tape(first, "甲/P1.mp4"), tape(rest, "乙/P2.mp4")) and T.join(tape(first, "甲/P1.mp4"), tape(rest, "甲/P2.mp4"))


def test_one_game_files_are_never_joined(whole, tmp_path):
    """旁边有 MetaTFT 记录的是一局一个文件：前一个结尾带着下一局的开头，也不把下一个文件接过来。"""
    first, rest = cut(*whole, 325.0)
    a, b = str(tmp_path / "2026-12-23 22.43 第1名.mp4"), str(tmp_path / "2026-12-23 23.20 第7名.mp4")
    assert T.record_of(Path(a)) == tmp_path / "2026-12-23 22.43 第1名.metatft.json"
    T.record_of(Path(a)).write_text("{}", encoding="utf-8")
    assert not T.join(tape(first, a), tape(rest, b))
    T.record_of(Path(a)).unlink()
    assert T.join(tape(first, a), tape(rest, b))


@pytest.mark.parametrize(("folder", "name"), [
    ("某人", "某人"), ("某人-1220", "某人"), ("某人 2026-12-20", "某人"), ("some_one_20261220", "some_one"),
    ("Player2", "Player2"), ("2026-12-20", "2026-12-20"),
])
def test_whose_recording_it_is(folder, name):
    assert T.who(Path(folder) / "P1.mp4") == name


def visit(rows, at, seconds, **theirs):
    """at 秒起切去看了 seconds 秒别人的直播：那边的读数也记了下来，切回来以后和那边不一样的再记一遍自己的。回合号比别的晚读到一眼。"""
    back = at + seconds
    mine = {r.kind: r.value for r in rows if r.kind in SHOWN and r.t < back}
    late = {"stage": 0.2, "result": 5.0}
    return sorted([*(r for r in rows if not at <= r.t < back), *(Reading(at + late.get(k, 0.0), k, v) for k, v in theirs.items()),
                   *(Reading(back + late.get(k, 0.0), k, mine[k]) for k in theirs if k in mine)], key=lambda r: r.t)


THEIRS = {"level": 10, "gold": 3, "health": [12, 2], "augments": [["DA_X"], ["DA_Y"], ["DA_Z"]], "shop": ["", "", "", "", ""], "items": [], "bar": True}


@pytest.mark.parametrize("looks", [
    [(100, 15, {"stage": "6-1", **THEIRS})],
    [(100, 15, {"stage": "6-1", **THEIRS}), (215, 20, {"stage": "6-3", **THEIRS, "result": {"place": 1}})],         # 看了两次，那边打完了
    [(365, 20, {"stage": "2-3", "level": 4, "gold": 9, "health": [98, 1]})],                                        # 那边打到的回合比自己早
    [(90, 40, {"stage": "6-1", **THEIRS})],                                                                        # 回来时自己的已经是下一回合了
])
def test_watching_someone_else_in_the_middle_of_a_game(whole, zh, table, looks):
    """打到一半切去看别人的直播：还是同一局，那边的回合、等级、血量、名次都不算自己的。"""
    rows, end = whole
    seen = rows
    for at, seconds, theirs in looks:
        seen = visit(seen, at, seconds, **theirs)
    assert len(build(seen, zh, table, end)) > 1                  # 不去掉的话会切成好几局
    (plain,), (game,) = build(rows, zh, table, end), build(tape((seen, end)).readings, zh, table, end)
    told = lambda g: [(r.stage, r.level, r.health, r.rolls, set(r.board.units)) for r in g.rounds]  # noqa: E731
    assert told(game) == told(plain) and (game.place, game.augments) == (plain.place, plain.augments) == (2, ("DA_ClearMind",))


def test_two_rounds_going_on_at_the_same_time():
    """文件一开头就在看别人，自己开了一局以后还时不时切回去看：两边的回合都接得上自己那一串，看得久的是自己的。"""
    stages = [(0, "5-6"), (40, "5-7"), (90, "1-2"), (120, "1-3"), (137, "6-1"), (156, "1-4"),
              (171, "6-1"), (175, "6-3"), (190, "7-7"), (192, "6-3"),                             # 刚切过去的一眼，和那边认错的一眼
              (204, "2-1"), (264, "2-2"), (330, "2-3")]
    rows = [Reading(float(t), "stage", stage) for t, stage in stages]
    assert T.visits(rows, 400.0) == [(137, 156), (171, 204)]


def test_staying_to_watch_after_going_out():
    """自己出局以后留在里面看别人打完，再开下一局：看的那几回合还是这一局的，不是切去看别人的直播。"""
    stages = [*((60 * k, stage) for k, stage in enumerate(("1-1", "1-2", "1-3", "1-4", "2-1", "2-2", "2-3"))),
              (420, "2-5"), (480, "2-6"), (540, "2-7"), (640, "1-1"), (700, "1-2"), (740, "1-3"), (800, "3-3"), (820, "1-4"), (880, "2-1")]
    rows = [Reading(float(t), "stage", stage) for t, stage in stages]
    out = [Reading(t, "health", [0, 8]) for t in (415.0, 450.0, 500.0, 560.0)]
    rows = sorted([*rows, *out], key=lambda r: r.t)
    assert T.visits(rows, 1000.0) == [(800, 820)]                # 下一局里又切回去看了一眼的，才是


def test_nothing_is_dropped_when_nobody_else_was_watched(whole):
    """打完一局接着打下一局、回合号认错了一会儿、录像剪掉了一段：都不是在看别人。"""
    rows, end = whole
    two = [*rows, *(Reading(r.t + end + 60, r.kind, r.value) for r in rows)]
    wrong = visit(rows, 100, 4, stage="7-1")
    short = [*(r for r in rows if r.t < 90), *(Reading(r.t - 300, r.kind, r.value) for r in rows if r.t >= 390)]
    for part, until in ((rows, end), (two, 2 * end + 60), (wrong, end), (short, end - 300)):
        assert T.visits(part, until) == [] and tape((part, until)).readings == sorted(part, key=lambda r: r.t)


def test_a_choice_left_open_ends_with_the_file(whole, zh, table):
    """选海克斯选到一半换的文件：那次选择到文件结尾为止，不会一直算到下一次。"""
    (first, at), rest = cut(*whole, 325.0)
    a = tape(([*first, Reading(320.0, "choice", {"kind": "augment", "cards": ["DA_BeltSmith1", "DA_ClearMind", "DA_TheTraitTree"]})], at))
    assert T.join(a, tape(rest))
    (pick,) = build(a.readings, zh, table, a.end)[0].picks
    assert (pick.t0, pick.t1) == (320.0, 325.0)


def test_pictures_come_from_the_file_they_are_in(monkeypatch):
    class Fake:
        def __init__(self, path):
            self.image = np.full((4, 4, 3), int(path.name[1:]), np.uint8)

        def at(self, times):
            return (Frame(self.image, t) for t in times if t < 100)            # 每个文件 100 秒，再往后取不到

    monkeypatch.setattr(T, "Video", Fake)
    a = T.Tape(Path("P1"), [], {"end": 100.0}, more=[(t, T.Tape(Path(p), [], {})) for t, p in ((101.0, "P2"), (202.0, "P3"))])
    assert [(f.image[0, 0, 0], f.t) for f in a.at([-1, 50.3, 100.5, 101, 150.3, 203])] == [
        (1, -1), (1, 50.3), (2, 101), (2, 150.3), (3, 203)]


# ---- 命令行 ----------------------------------------------------------------------


@pytest.fixture()
def folder(whole, zh, planner, tmp_path, monkeypatch):
    """一个文件夹：P1 结尾是半局，P2 整个都是那一局，P10 是那一局的结尾；P11 是单独的一局。"""
    rows, end = whole
    first, (rest, left) = cut(rows, end, 200.0)
    second, third = cut(rest, left, 95.0)
    for name, part in zip(("P1.mp4", "P2.mp4", "P10.mp4", "P11.mp4"), (first, second, third, (rows, end))):
        (tmp_path / name).write_bytes(b"")
        cli.save_readings((tmp_path / name).with_suffix(cli.READINGS), part[0], {"version": VERSION, "end": part[1], "bar": 0.7, "lang": "zh"})
    monkeypatch.setattr(cli.Session, "snap", lambda self, lang: zh)
    monkeypatch.setattr(cli.Session, "planner", lambda self: planner)
    monkeypatch.setattr(cli.Session, "patch_day", lambda self: "2026-12-18")
    return tmp_path


def test_a_folder_joins_the_files_of_one_game(folder, capsys):
    assert [p.name for p in cli.expand([folder])] == ["P1.mp4", "P2.mp4", "P10.mp4", "P11.mp4"]
    assert cli.main([str(folder)]) == 0
    said = capsys.readouterr()
    assert "[1/4] P1（后面在 P2、P10）：第 2" in said.out and "[4/4] P11：第 2" in said.out and "[2/4]" not in said.out
    assert "2 局，平均第 2.00" in said.out and said.err.count("接上了") == 2 and "只录到半局" not in said.out
    assert cli.main([str(folder), "--round", "4-2"]) == 0
    assert capsys.readouterr().out.count("\n4-2（") == 2


def test_half_games_are_listed_but_not_counted(folder, capsys):
    """只有后半局的录像：写出来，不算进平均名次。"""
    for name in ("P1", "P2"):
        (folder / f"{name}.mp4").unlink()
        (folder / f"{name}.readings.jsonl").unlink()
    assert cli.main([str(folder), "--summary"]) == 0
    said = capsys.readouterr().out
    assert "1 局，平均第 2.00" in said and "只录到半局、没算进去的 1 局：P10（" in said
    assert [g["half"] for g in json.loads((folder / "汇总.json").read_text(encoding="utf-8"))] == [True, False]


def test_recordings_from_an_older_patch_are_not_compared(folder, capsys):
    """文件名上的日期比现在的版本早：阵容强弱变了，写明白，不和选路比；节奏、手里有什么照样写。"""
    for end in (".mp4", ".readings.jsonl"):
        (folder / f"P11{end}").rename(folder / f"2026-12-10 P11{end}")
    assert cli.main([str(folder)]) == 0
    assert "1 局是 19.2b 以前录的" in capsys.readouterr().out
    rows, old, new = (folder / "汇总.txt").read_text(encoding="utf-8").split("\n\n")[1:]
    assert rows.startswith("每局一行：\n") and len(rows.splitlines()) == 4
    assert "录像是 2026-12-10 的，早于现在的版本 19.2b" in old and "3-2 6 级" in old and "选路首选" not in old and "节奏" in old
    assert "早于现在的版本" not in new and "选路首选" in new
    assert [T.recorded(Path(x)) for x in ("20261210_1.mp4", "对局 2026.mp4", "BV1202612109.mp4")] == ["2026-12-10", "", ""]


def test_the_first_day_of_a_patch_is_remembered(monkeypatch, tmp_path):
    """MetaTFT 只往回看 7 天：版本满一周以后，它说的开始那天一天天往后挪，头几天的录像就全成了旧版本的。见过的最早那天要记着。"""
    monkeypatch.setenv("TFT_KIT_CACHE", str(tmp_path))
    patch = {"patch": "20.1", "b_patch_version": None}
    monkeypatch.setattr(cli.CachingClient, "patch", lambda self: patch)
    for start, day in (("2027-01-13T19:02:11Z", "2027-01-13"), ("2027-01-15T00:00:00.085Z", "2027-01-13"), (None, "2027-01-13")):
        patch["start"] = start
        assert cli.Session().patch_day() == day
    patch |= {"patch": "20.2", "start": "2027-01-27T00:00:00.085Z"}
    assert cli.Session().patch_day() == "2027-01-27"
    patch |= {"patch": "19.2", "b_patch_version": "b", "start": "2026-12-21T00:00:00.085Z"}
    assert cli.Session().patch_day() == "2026-12-18"


# ---- 名字很长的录像 ----------------------------------------------------------------


ONE, TWO = "[BV1xx411c7mD]", "[BV1yy411c7mE]"


@pytest.mark.parametrize(("names", "short"), [
    ([f"2026-12-20 【某人】19.1b 直播回放 {ONE} P01", f"2026-12-20 【某人】19.1b 直播回放 {ONE} P02"], ["2026-12-20 P01", "2026-12-20 P02"]),
    ([f"2026-12-20 直播回放 {ONE} P01 上半场", f"2026-12-21 直播回放 {TWO} P01 上半场"], ["2026-12-20 P01", "2026-12-21 P01"]),
    ([f"2026-12-20 【甲】直播回放 {ONE} P01", f"2026-12-20 【乙】直播回放 {TWO} P01"], ["【甲】直播回放", "【乙】直播回放"]),       # 两个人同一天的
    ([f"2026-12-20 直播回放 {ONE} P01", f"2026-12-20 直播回放 {TWO} P01"], [ONE, TWO]),                                # 只有编号分得清
    (["2026-12-20 晚上的回放 上", "2026-12-20 晚上的回放 下"], ["晚上的回放 上", "晚上的回放 下"]),                         # 标题里的字去掉就分不清
    (["2026-12-23 22.43 第1名 [v1234567890_20695]", "2026-12-23 23.20 第7名 [v1234567890_22917]"], ["2026-12-23 22.43", "2026-12-23 23.20"]),       # 一局一个文件的
    (["对局 1", "对局 2"], ["对局 1", "对局 2"]),                                                                 # 本来就短
    ([f"2026-12-20 【某人】直播回放 {ONE}"], [f"2026-12-20 【某人】直播回放 {ONE}"]), ([], []),
])
def test_long_names_keep_only_the_words_that_tell_them_apart(names, short):
    assert T.short_names(names) == short


def test_long_names_are_short_in_the_summary(whole, folder, capsys):
    """下载来的回放名字很长：汇总里写短的，网页和 JSON 里还是全名；照抄汇总里的名字就能只看那一局。"""
    title = "2026-12-20 【某人】19.2B 直播回放，一共八小时 [BV1xx411c7mD]"
    for path in list(folder.iterdir()):
        name, dot, rest = path.name.partition(".")
        path.rename(folder / f"{title} P{int(name[1:]):02d}{dot}{rest}")
    assert cli.main([str(folder)]) == 0
    said = capsys.readouterr()
    assert "[1/4] 2026-12-20 P01（后面在 2026-12-20 P02、2026-12-20 P10）：第 2" in said.out and "[4/4] 2026-12-20 P11：第 2" in said.out
    assert title not in said.out.split("存好了")[0] and title not in said.err
    assert [g["video"] for g in json.loads((folder / "汇总.json").read_text(encoding="utf-8"))] == [f"{title} P01.mp4", f"{title} P11.mp4"]
    assert f"{title} P01（后面在 {title} P02、{title} P10）" in (folder / f"{title} P01.html").read_text(encoding="utf-8")

    for wanted in ("2026-12-20 P01（后面在 2026-12-20 P02、2026-12-20 P10）", "P01"):
        assert cli.main([str(folder), "--game", wanted, "--round", "4-2"]) == 0
        assert (said := capsys.readouterr().out).count("\n4-2（") == 1 and "P11" not in said
    assert cli.main([str(folder), "--game", "2026-12-20 P11"]) == 0
    said = capsys.readouterr().out
    assert said.startswith("\n2026-12-20 P11：第 2") and "节奏" in said and "P01" not in said
    assert cli.main([str(folder), "--game", "P01 第 2 局"]) == 2 and "没有叫“P01 第 2 局”的局" in capsys.readouterr().err


@pytest.mark.parametrize("platform, asked", [("win32", [0x80000001]), ("linux", [])])
def test_windows_does_not_fall_asleep_while_it_works(monkeypatch, platform, asked):
    """成批认要一两个小时，没人碰电脑会自己睡着，认到一半就断了。"""
    said = []
    monkeypatch.setattr(cli.sys, "platform", platform)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(SetThreadExecutionState=said.append)), raising=False)
    cli.stay_awake()
    assert said == asked
