"""开发版自己读屏幕（dev/watch.py）：假的游戏窗口里放一段假录像，看它认出什么、什么时候算、看不到时怎么说。文字识别是真的。"""

from __future__ import annotations

import json

import pytest
from PIL import Image, ImageDraw

from live_fake import GAME, Desk, bilingual, painter
from tft_fake import details, planner as plain_planner, snap  # noqa: F401
from tft_helper.dev import watch as W
from tft_helper.dev.journal import Journal
from tft_helper.vision.ocr import OcrUnavailable, create_engine
from tft_helper.vision.screen import CLIENT_LEAGUE, GameWindow, Rect
from tft_helper.vision.watcher import NOTE_BACKGROUND, NOTE_BLANK, NOTE_NO_WINDOW, RELEASE_S
from tft_helper.vod.store import load_readings
from vod_fake import FakeVideo, Script, font, item, table, trait_panel, unit, units, zh  # noqa: F401


@pytest.fixture(scope="module")
def planner(plain_planner, details):  # noqa: F811
    return bilingual(plain_planner, details)


@pytest.fixture(scope="module")
def engine():
    """只加载一次，每个测试共用。"""
    try:
        made = create_engine()
    except OcrUnavailable as exc:
        pytest.skip(str(exc))
    return lambda: made


@pytest.fixture(scope="module")
def video(planner, table):  # noqa: F811
    """大半分钟的假对局：买牌、点开一个人看看、三选一、升级、换阵、合装备，最后血量掉了。"""
    snap = painter(planner).snap
    g = Script(snap, table, stage="2-1", level=4, xp=(2, 6), gold=10, health=(100, 1), shop=units("Sett Nasus Varus Kennen Elise"))
    g.board("Olaf Taric", 4).buy(1).board("Olaf Taric Nasus", 6, items=(item("BFSword"), item("ChainVest")))
    g.wait(3, away="other", who=4, theirs=trait_panel(units("Draven Braum Olaf Illaoi"), snap, table))
    g.board("Olaf Taric Nasus", 9, away="", who=0, stage="2-2", gold=20, shop=units("Illaoi Lucian KSante Ziggs Sett"), health=(92, 3))
    g.wait(3, away="choice", cards=("DA_BeltSmith1", "DA_EpicRolldown", "DA_ClearMind"), stage="2-3", level=6, xp=(4, 20), gold=30)
    g.board("Olaf Taric Nasus", 3, away="", augments=("DA_ClearMind",), shop=units("Thresh Mel Jhin Sett Olaf")).buy(0).buy(1).buy(2)
    g.board("Nasus Thresh Mel Jhin", 9, items=())
    return FakeVideo(g.steps, painter(planner))


def notes(seen) -> list[str]:
    return list(dict.fromkeys(v.note for _, v in seen))


@pytest.fixture(scope="module")
def watched(planner, engine, video, tmp_path_factory):
    folder = tmp_path_factory.mktemp("live")
    desk = Desk(video)
    watcher = desk.watcher(planner, engine, journal=Journal(folder))
    seen = desk.watch(watcher, video.duration)
    watcher.close()
    return watcher, seen, folder


def test_it_reads_the_game_from_the_screen(watched, planner):
    """准备图标、对准购买框，然后一直看着：第几回合、几级、手里有谁都认得出来，也排得出三条路。"""
    watcher, seen, _ = watched
    assert notes(seen) == [W.NOTE_ICONS, W.NOTE_AIMING, W.NOTE_WATCHING]
    last = seen[-1][1]
    now = last.view.now
    assert (now.stage, now.level, now.gold, now.health) == ("2-3", 6, 18, 92)
    assert set(now.board) == set(units("Nasus Thresh Mel Jhin"))
    assert now.hand.copies[unit("Thresh")] == 1 and dict(now.hand.built) == {"DA_EdgeOfNight": 1} and now.hand.augments == {"DA_ClearMind"}
    assert last.view.pick.comp.id == "431004" and 1 <= len(last.view.routes) <= 3          # 古典乐 锤石
    assert last.lost == () and last.planner is planner


def test_it_notes_whose_board_was_looked_at(watched):
    """点开一个人看了三秒：他场上是谁记住了，选路时算同行。"""
    _, seen, _ = watched
    view = seen[-1][1].view
    (foe,), (guess,) = view.now.foes, view.rivals.guesses
    assert (foe.who, foe.stage) == (0, "2-1") and {u for u, p in guess.on.items() if p > .5} == set(units("Draven Braum Olaf Illaoi"))
    assert view.now.hand.rivals["DA_Draven19"] > 1


def test_it_answers_within_two_seconds(watched, video):
    """局面变了，两秒里页面上就要看得到；没变的时候几秒才算一次。"""
    watcher, seen, _ = watched
    changed = next(start for start, screen in video.steps if screen.stage == "2-3" and screen.shop[0] == "" and screen.shop[2] == "")
    assert min(t for t, v in seen if v.view.now and unit("Jhin") in (v.view.now.hand.copies or {})) - changed < 2.0
    assert watcher.looks < video.duration                                                   # 最快一秒一次


def test_a_new_board_shows_once_it_settles(watched, video):
    """场上换了人，三秒没再动，页面上马上就是新的：看到的那一眼最多晚一秒，看够了不用再等下一次。"""
    _, seen, _ = watched
    changed = next(start for start, screen in video.steps if screen.panel == video.steps[-1][1].panel)
    assert 3.0 <= min(t for t, v in seen if v.view.now and set(v.view.now.board) == set(units("Nasus Thresh Mel Jhin"))) - changed < 4.5


def test_what_it_saw_is_kept_on_this_pc(watched, video):
    """认出来的读数和录像的一样存着，每个定阵点说了什么也记着。"""
    _, seen, folder = watched
    (path,) = folder.glob("对局 *.readings.jsonl")
    readings, meta = load_readings(path)
    assert (meta["lang"], meta["bar"], meta["size"], meta["set"]) == ("en", pytest.approx(67, abs=1), [1920, 1080], "TFTSet19") and readings[0].t == 0.0
    assert [r.value for r in readings if r.kind == "stage"] == ["2-1", "2-2", "2-3"] and meta["end"] == readings[-1].t
    assert '"stage": "2-2"' in path.with_name(path.name.replace(".readings.jsonl", ".json")).read_text("utf-8")


def test_slow_looks_are_written_down(planner, engine, video, tmp_path):
    """哪一眼看慢了、慢在哪一步、晚了多久，什么时候切出去了，都存着：漏了一张牌，过后查得出为什么。一认出是第几回合就先存一次。"""
    desk = Desk(video)
    watcher = desk.watcher(planner, engine, journal=Journal(tmp_path))
    kept = lambda: json.loads(next(p for p in tmp_path.glob("*.json")).read_text("utf-8"))  # noqa: E731
    desk.watch(watcher, 15)
    first = kept()
    assert first["slow"] == [] and [note for _, note in first["notes"]] == [W.NOTE_ICONS, W.NOTE_AIMING, W.NOTE_WATCHING]

    grab = desk.grab

    def slowly(rect):
        desk.t += 1.5
        return grab(rect)

    desk.grab, began = slowly, desk.t
    late = watcher.poll().next_poll + 2                                                     # 说好的时间过了两秒才看下一眼
    desk.grab, desk.t = grab, desk.t + late
    watcher.poll()
    desk.window = GameWindow(GAME, False)
    watcher.poll()
    watcher.close()
    after = kept()
    stuck, overdue = after["slow"]
    assert stuck["took"] == stuck["steps"]["截图"] == 1.5 and stuck["late"] == 0.0 and set(stuck["steps"]) == {"准备", "截图", "认", "算"}
    assert overdue["late"] == 2.0 and overdue["took"] == 0.0 and overdue["t"] - stuck["t"] == pytest.approx(desk.t - began, abs=.02)
    assert [note for _, note in after["notes"]] == [W.NOTE_ICONS, W.NOTE_AIMING, W.NOTE_WATCHING, NOTE_BACKGROUND]


def test_our_own_window_is_not_read_as_the_game(planner, engine, video):
    """小窗盖着血量，上面还写着大大的数字：涂黑再认，不会当成血量，也说得出盖住了什么。"""
    desk = Desk(video)
    ours = Image.new("RGB", (420, 680), (17, 21, 31))
    for y in range(20, 660, 40):
        ImageDraw.Draw(ours).text((320, y), "55", font=font(24), fill=(240, 240, 240))
    desk.ours = [(Rect(GAME.left + GAME.width - 444, GAME.top + 80, 420, 680), ours)]
    last = desk.watch(desk.watcher(planner, engine), 14)[-1][1]
    assert last.note == W.NOTE_WATCHING and last.lost == ("血量",)
    assert last.view.now.health is None and last.view.now.gold == 8 and unit("Nasus") in last.view.now.board
    desk.ours = [(Rect(0, 0, 80, 60), ours.resize((80, 60)))]                               # 挪开了，只蹭到游戏窗口的一个角
    last = desk.watch(desk.watcher(planner, engine), 22)[-1][1]
    assert last.lost == () and last.view.now.health == 92


def test_it_says_why_it_cannot_see(planner, engine, video):
    desk = Desk(video)
    ready = [None]
    watcher = desk.watcher(lambda: ready[0], engine)
    first = lambda: watcher.poll()  # noqa: E731
    assert first().note == W.NOTE_NO_DATA                                                    # 阵容详情还没下载好
    ready[0] = planner
    desk.window = None
    assert first().note == NOTE_NO_WINDOW
    desk.window = GameWindow(GAME, True, CLIENT_LEAGUE)
    assert first().note == W.NOTE_OLD_CLIENT
    desk.window = GameWindow(GAME, False)
    assert first().note == NOTE_BACKGROUND
    desk.window = GameWindow(Rect(0, 0, 1000, 562), True)
    assert first().note == W.NOTE_SMALL
    desk.window = GameWindow(GAME, True)
    assert [first().note, first().note] == [W.NOTE_ICONS, W.NOTE_AIMING]
    desk.dark = True
    assert first().note == NOTE_BLANK
    desk.broken = True
    assert first().note == "截图失败：锁屏了" and desk.closed == 1

    def missing():
        raise OcrUnavailable("模型文件缺了")

    watcher = Desk(video).watcher(planner, missing)
    assert [watcher.poll().note, watcher.poll().note, watcher.poll().note][1:] == ["文字识别不可用：模型文件缺了"] * 2


def test_the_same_game_goes_on_after_a_break(planner, engine, video):
    """游戏窗口不见了半分钟（掉线重连）：文字识别放掉，回来以后重新对准，前面认出来的还在；窗口换了大小也一样。"""
    desk = Desk(video)
    watcher = desk.watcher(planner, engine)
    desk.watch(watcher, 13)
    before = desk.t
    desk.window = None
    gone = desk.watch(watcher, before + RELEASE_S + 3)
    assert notes(gone) == [NOTE_NO_WINDOW] and watcher._text is None and desk.closed == 1
    assert gone[-1][1].view.now.stage == "2-1"                                               # 还显示着最后看到的
    desk.t, watcher._began = before, 0.0
    watcher._gone_at = None
    watcher._shown_at = before
    desk.window = GameWindow(Rect(0, 0, 2560, 1440), True)
    seen = desk.watch(watcher, video.duration)
    assert notes(seen) == [W.NOTE_AIMING, W.NOTE_WATCHING]
    now = seen[-1][1].view.now
    assert now.stage == "2-3" and set(now.board) == set(units("Nasus Thresh Mel Jhin")) and [r.stage for r in now.rounds] == ["2-1", "2-2", "2-3"]


def test_it_looks_less_often_in_the_lobby(planner, engine):
    g = Script(painter(planner).snap, None, shop=units("Sett Nasus Varus Kennen Elise")).wait(4).wait(300, away="lobby")
    desk = Desk(FakeVideo(g.steps, painter(planner)))
    seen = desk.watch(desk.watcher(planner, engine), 140)
    assert notes(seen) == [W.NOTE_ICONS, W.NOTE_AIMING, W.NOTE_WATCHING, W.NOTE_IDLE]
    assert seen[-1][1].next_poll == pytest.approx(W.IDLE_S) and seen[-5][1].next_poll == pytest.approx(W.IDLE_S)


def test_winning_without_a_word_on_the_screen(planner, engine, table, tmp_path):  # noqa: F811
    """赢了以后没有“第几名”的大字，直接回了大厅：自己的购买框一分钟没再出现，就知道打完了，拿了第一。中间切出去的时间不算。"""
    g = Script(painter(planner).snap, table, stage="6-2", level=6, xp=(4, 20), gold=30, health=(40, 1), shop=units("Sett Nasus Varus Kennen Elise"))
    g.board("Nasus Thresh Mel Jhin", 12).wait(300, away="lobby")
    desk = Desk(FakeVideo(g.steps, painter(planner)))
    watcher = desk.watcher(planner, engine, journal=Journal(tmp_path))
    desk.watch(watcher, 40)
    desk.t = 140.0                                                                           # 切出去一百秒再回来
    seen = desk.watch(watcher, 200)
    done = next(t for t, v in seen if v.view.now.over)
    assert 160 < done < 180 and seen[0][1].after == () and seen[-1][1].after[0].startswith("第 1 名")
    assert '"place": 1' in next(tmp_path.glob("*[0-9].json")).read_text("utf-8")


def test_new_data_in_the_middle_of_a_game(planner, details, engine, video):  # noqa: F811
    """数据每小时更新一次：这一局接着看，首选不会因为换了数据就重说一遍。"""
    desk, using = Desk(video), [planner]
    watcher = desk.watcher(lambda: using[0], engine)
    before = desk.watch(watcher, 18)[-1][1]
    using[0] = bilingual(planner, details)
    after = desk.watch(watcher, 22)[-1][1]
    assert after.planner is using[0] and after.note == W.NOTE_WATCHING
    assert after.view.now.stage == "2-2" and after.view.since == before.view.since and after.view.pick.comp.id == before.view.pick.comp.id
