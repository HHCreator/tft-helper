"""录像识别：从画面上读东西。画面是照着真实位置画出来的（见 vod_fake.py），文字识别是真的跑。"""

from __future__ import annotations

import json
import re

import numpy as np
import pytest

from vod_fake import (  # noqa: F401 — zh / en / table 是 fixture
    FakeVideo,
    Painter,
    Screen,
    Script,
    en,
    item,
    pattern,
    replace,
    table,
    trait_panel,
    unit,
    units,
    zh,
)
from tft_helper.vision.ocr import OcrUnavailable
from tft_helper.vod import cli
from tft_helper.vod import hud as H
from tft_helper.vod.board import TraitPanel
from tft_helper.vod.debug import annotate, describe, values
from tft_helper.vod.game import build
from tft_helper.vod.hud import Frame, Hud, find_bar, settle_bar
from tft_helper.vod.icons import AugmentIcons, IconFiles, ItemIcons, item_order
from tft_helper.vod.reader import HudReader, Names, Reading, calibrate, scan
from tft_helper.vod.text import NameIndex, TextReader
from tft_helper.vod.video import Video, VideoError


@pytest.fixture(scope="module")
def text() -> TextReader:
    try:
        return TextReader()
    except OcrUnavailable as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="module")
def icons(zh):
    return (ItemIcons({i: pattern(i) for i in zh.items}), AugmentIcons({a: pattern(a, True) for a in zh.augments}))


@pytest.fixture(scope="module")
def reader(en, text, icons) -> HudReader:
    return HudReader(Names(en), text, Hud(), *icons)


@pytest.fixture(scope="module")
def screen(en, table) -> Screen:
    board = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf")
    return Screen("4-2", 8, (22, 68), 53, (*units("Senna Draven Yone Taric"), ""), trait_panel(board, en, table), (8, 8), (62, 3),
                  (item("BFSword"), item("SparringGloves"), "DA_InfinityEdge"), ("DA_BeltSmith1", "DA_ClearMind"))


# ---- 对准 --------------------------------------------------------------------


@pytest.mark.parametrize("dx", [0, 67, -40])
def test_bottom_bar_is_found_wherever_it_is(en, screen, dx):
    frame = Frame(Painter(en, dx)(screen))
    assert find_bar(frame) == pytest.approx(dx, abs=1)
    assert Hud(dx).bar_visible(frame)
    assert Hud(dx).shop_costs(frame) == (3, 3, 4, 1, 0)


def test_no_bar_on_other_screens(en, screen):
    paint = Painter(en)
    for away in ("other", "choice"):
        frame = Frame(paint(replace(screen, away=away)))
        assert find_bar(frame) is None and not Hud().bar_visible(frame)
    # 商店里不到三张卡时对不准，宁可说找不到
    assert find_bar(Frame(paint(replace(screen, shop=(*units("Senna Yone"), "", "", ""))))) is None


def test_two_frames_must_agree_on_the_shift():
    assert settle_bar([67.0, None, 66.0, 300.0]) == 66.5
    assert settle_bar([67.0, 300.0]) is None and settle_bar([None]) is None


def test_wide_and_big_screens(en, screen, reader):
    """带鱼屏：左边的贴左边，右边的贴右边；1440p：先缩小到一样大再认。"""
    wide = Frame(Painter(en, width=2560)(screen))
    assert find_bar(wide) == pytest.approx(0, abs=1)
    assert (reader.stage(wide), reader.gold(wide), reader.health(wide)) == ("4-2", 53, (62, 3))
    import cv2

    big = Frame(cv2.resize(Painter(en)(screen), None, fx=4 / 3, fy=4 / 3, interpolation=cv2.INTER_CUBIC))
    assert find_bar(big) == pytest.approx(0, abs=1)
    assert (reader.stage(big), reader.gold(big), reader.level(big)) == ("4-2", 53, 8)


def test_language_is_the_one_with_more_known_names(en, zh, text, screen):
    paint = Painter(en, 67)
    frames = [Frame(paint(s), t) for t, s in enumerate((screen, replace(screen, away="other"), replace(screen, gold=12)))]
    hud, names, share = calibrate(frames, [Names(zh), Names(en)], text)
    assert hud.bar_dx == pytest.approx(67, abs=1) and names.snap.lang == "en_us" and share == 1.0
    assert calibrate(frames[1:2], [Names(en)], text) is None


# ---- 一帧 --------------------------------------------------------------------


def test_everything_on_one_frame(en, reader, screen):
    frame = Frame(Painter(en)(screen))
    assert reader.stage(frame) == "4-2" and reader.level(frame) == 8 and reader.xp(frame) == (22, 68)
    assert reader.gold(frame) == 53 and reader.unit_count(frame) == (8, 8) and reader.health(frame) == (62, 3)
    assert reader.shop_names(frame, reader.hud.shop_costs(frame)) == [*units("Senna Draven Yone Taric"), ""]
    assert reader.items.read(reader.hud, frame) == screen.items
    assert [ids[0] for ids in reader.augments.read(reader.hud, frame)] == list(screen.augments)
    seen = reader.traits(frame)
    assert seen["missing"] == 0 and seen["hidden"] == screen.panel.hidden
    assert seen["rows"] == [[r.trait, r.count, r.active] for r in screen.panel.rows]


def test_things_missing_from_metatft_do_not_hide_the_rest(en, zh, text, icons, screen):
    """一个羁绊的名字对不上、装备栏里和已选海克斯里各有一个没见过的图标：别的照样认，对不上的单独标出来。"""
    lost = screen.panel.rows[1].trait
    names = Names(en)
    names.traits = NameIndex([(t.name, t.id) for t in en.traits.values() if t.id != lost])
    reader = HudReader(names, text, Hud(), *icons)
    odd = replace(screen, items=("DA_InfinityEdge", "DA_NewThing", item("BFSword")), augments=("DA_ClearMind", "DA_NewOne", "DA_BeltSmith1"))
    frame = Frame(Painter(en)(odd))
    assert reader.items.read(reader.hud, frame) == ("DA_InfinityEdge", "", item("BFSword"))
    assert [ids[:1] for ids in reader.augments.read(reader.hud, frame)] == [("DA_ClearMind",), (), ("DA_BeltSmith1",)]
    seen = reader.traits(frame)
    assert seen["missing"] == 1 and lost not in [row[0] for row in seen["rows"]]
    assert len(seen["rows"]) == len(screen.panel.rows) - 1


def test_items_sharing_one_icon_are_read_as_the_ordinary_one(screen, en):
    """光明版和普通版的图标一样：认成普通版，而不是因为分不清就当没认出来。"""
    order = item_order({"DA_AEdge_Radiant": "radiant", "DA_InfinityEdge": "craftable", item("BFSword"): "component"})
    assert order == [item("BFSword"), "DA_InfinityEdge", "DA_AEdge_Radiant"]
    same = {"DA_AEdge_Radiant": pattern("DA_InfinityEdge")}
    bank = ItemIcons({i: same.get(i, pattern(i)) for i in order})
    assert bank.ids == order[:2]
    frame = Frame(Painter(en)(replace(screen, items=("DA_InfinityEdge", item("BFSword")))))
    assert bank.read(Hud(), frame) == ("DA_InfinityEdge", item("BFSword"))


def test_two_character_names_survive_one_wrong_character():
    names = NameIndex([("卡莎", "a"), ("卡尔萨斯", "b"), ("凯隐", "c"), ("凯南", "d"), ("Vi", "e")], short=0.5)
    assert names.match("卡沙").id == "a" and names.match("卡莎").score == 1.0
    assert names.match("凯") is None                     # 凯隐、凯南都像，不猜
    assert names.match("Va") is None                     # 英文短名不放宽
    assert NameIndex([("卡莎", "a")]).match("卡沙") is None


@pytest.mark.parametrize("value", [1, 4, 10, 11, 17, 46, 100, 138])
def test_gold_numbers(en, reader, screen, value):
    assert reader.gold(Frame(Painter(en)(replace(screen, gold=value)))) == value


def test_choice_screens(en, reader, screen):
    paint = Painter(en)
    cards = ("DA_BeltSmith1", "DA_EpicRolldown", "DA_TheTraitTree")
    frame = Frame(paint(replace(screen, away="choice", cards=cards)))
    assert reader.choosing(frame)
    assert (reader.choice(frame).kind, reader.choice(frame).cards) == ("augment", cards)
    things = ("DA_InfinityEdge", "DA_GiantSlayer", "DA_Bloodthirster")
    choice = reader.choice(Frame(paint(replace(screen, away="choice", cards=things))))
    assert (choice.kind, choice.cards) == ("item", things)
    assert not reader.choosing(Frame(paint(screen)))


def test_blank_picture_reads_as_nothing(reader):
    frame = Frame(np.zeros((1080, 1920, 3), np.uint8))
    assert reader.stage(frame) is None and reader.gold(frame) is None and reader.traits(frame) is None
    assert reader.health(frame) is None and reader.unit_count(frame) is None and reader.choice(frame) is None


def test_names_are_only_matched_within_reach():
    index = NameIndex([("Renata Glasc", "a"), ("Malphite", "b"), ("Maokai", "c"), ("Jinx", "d")])
    assert index.match("Renata Glase").id == "a" and index.match("Maoki", {"b", "c"}).id == "c"
    assert index.match("Maokai", {"b"}) is None          # 知道不是这一费的，不硬凑
    assert index.match("Qqqq") is None and index.match("") is None


def test_shared_augment_icons_give_every_candidate(zh):
    same = pattern("shared", True)
    bank = AugmentIcons({"a": same, "b": same, "c": pattern("other", True)})
    import cv2

    area = np.zeros((41, 41), np.uint8)
    area[:] = cv2.resize(same[..., 0], (43, 43), interpolation=cv2.INTER_AREA)[1:42, 1:42]
    assert set(bank.match(np.repeat(area[..., None], 3, axis=2))) == {"a", "b"}
    assert bank.match(np.zeros((41, 41, 3), np.uint8)) == ()


def test_icons_are_downloaded_once_and_missing_ones_skipped(tmp_path):
    from io import BytesIO

    from PIL import Image

    data = BytesIO()
    Image.fromarray(pattern("x")).save(data, "PNG")
    asked = []

    def fetch(url):
        asked.append(url)
        if "bad" in url:
            raise OSError("HTTP 404")
        return data.getvalue()

    files = IconFiles(tmp_path, fetch)
    assert set(files.load("items", ["DA_Good", "DA_Bad"])) == {"DA_Good"}
    assert set(files.load("items", ["DA_Good"])) == {"DA_Good"}
    assert sum("good" in u for u in asked) == 1 and all(u.startswith("https://cdn.metatft.com/") for u in asked)
    assert files.png("items", "DA_Good") == data.getvalue() and files.png("items", "DA_Bad") is None


def test_check_picture_marks_every_box(en, zh, reader, screen):
    frame = Frame(Painter(en)(screen), 125.0)
    read = values(frame, reader)
    picture = np.asarray(annotate(frame, reader, read))
    assert picture.shape == frame.image.shape and (picture != frame.image).any()
    said = describe(frame, read, zh)
    assert "2:05" in said and "回合 4-2" in said and "金币 53" in said and zh.name(unit("Senna")) in said and "空" in said


# ---- 一段录像 ----------------------------------------------------------------


@pytest.fixture(scope="module")
def recorded(en, table):
    """不到一分钟的假对局：买牌、搜牌、看别人、三选一（换过一张）、升级、换阵、合装备。"""
    g = Script(en, table, stage="2-1", level=4, xp=(2, 6), gold=10, health=(100, 1), shop=units("Sett Nasus Varus Kennen Elise"))
    g.board("Olaf Taric", 2).buy(1).board("Olaf Taric Nasus").roll("Galio Kayn Annie Taric Ziggs")
    g.roll("Lux Sett Annie Olaf Kayn", first_buy=0)
    g.board("Olaf Taric Nasus Galio", 3, items=(item("BFSword"), item("ChainVest"))).board("Olaf Taric Nasus Galio", 4, fight=True)
    g.board("Olaf Taric Nasus Galio", 2, stage="2-2", gold=11, shop=units("Illaoi Lucian KSante Ziggs Sett"), health=(92, 3))
    g.wait(2, away="other").wait(1, away="").buy(2).buy(1).board("Galio Lucian Nasus KSante", 6)
    g.wait(2, away="choice", cards=("DA_BeltSmith1", "DA_EpicRolldown", "DA_TheTraitTree"), stage="2-3",
           shop=units("Thresh Mel Jhin Sett Olaf"), gold=30, level=6, xp=(4, 20), health=(80, 5))
    g.wait(2, cards=("DA_BeltSmith1", "DA_EpicRolldown", "DA_ClearMind"))
    g.board("Galio Lucian Nasus KSante", 3, away="", augments=("DA_ClearMind",)).buy(0).buy(2)
    g.board("Galio Lucian Nasus KSante Thresh Jhin", 6, items=())
    return g


def test_a_whole_recording(en, zh, table, text, icons, recorded):
    video = FakeVideo(recorded.steps, Painter(en, 67))
    hud, names, _ = calibrate([video.frame(t) for t in (0.5, 1.5, 8)], [Names(en)], text)
    readings = scan(video, HudReader(names, text, hud, *icons))
    (game,) = build(readings, zh, table, video.duration)
    assert [r.stage for r in game.rounds] == ["2-1", "2-2", "2-3"]
    first, second, third = game.rounds
    assert [(r.level, r.gold_start, r.gold_end, r.health, r.rank) for r in game.rounds] == [
        (4, 10, 1, 100, 1), (4, 11, 6, 92, 3), (6, 30, 22, 80, 5)]
    assert first.rolls == 2 and second.rolls == third.rolls == 0
    assert [(e.unit, e.guessed) for e in first.bought] == [(unit("Nasus"), False), (unit("Galio"), True)]
    assert [e.unit for e in second.bought] == list(units("KSante Lucian"))
    assert [e.unit for e in third.bought] == list(units("Thresh Jhin"))
    assert set(first.board.units) == set(units("Olaf Taric Nasus Galio"))
    assert set(second.board.units) == set(units("Galio Lucian Nasus KSante")) and second.board.sure
    assert set(third.entered) == set(units("Thresh Jhin")) and third.comp == "431004"
    assert [(e.kind, e.item) for e in third.items] == [("craft", "DA_EdgeOfNight")]
    (pick,) = game.picks
    assert pick.stage == "2-3" and pick.offered[2] == ("DA_TheTraitTree", "DA_ClearMind") and pick.picked == "DA_ClearMind"


# ---- 视频文件和命令行 --------------------------------------------------------


@pytest.fixture(scope="module")
def clip(tmp_path_factory, en, screen):
    import cv2

    path = tmp_path_factory.mktemp("vod") / "对局 1.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (1920, 1080))
    if not writer.isOpened():
        pytest.skip("这台机器的 OpenCV 不能写视频")
    paint = Painter(en, 67)
    for gold, stage in ((12, "4-1"), (53, "4-2")):
        image = np.ascontiguousarray(paint(replace(screen, gold=gold, stage=stage))[..., ::-1])
        for _ in range(35):
            writer.write(image)
    writer.release()
    return path


def test_video_gives_frames_at_the_wanted_pace(clip):
    video = Video(clip)
    assert (video.width, video.height, round(video.fps)) == (1920, 1080, 10) and video.duration == pytest.approx(7, abs=0.2)
    source = video.frames()
    times = [next(source).t]
    times += [source.send(1.0).t for _ in range(4)]
    source.close()
    assert np.diff(times) == pytest.approx([1.0] * 4, abs=0.11)
    assert [f.t for f in Video(clip, start=5, end=6).frames()][0] == pytest.approx(5, abs=0.2)
    assert len(list(video.at([1, 5]))) == 2


def test_video_errors_are_readable(tmp_path):
    with pytest.raises(VideoError, match="找不到文件"):
        Video(tmp_path / "没有.mp4")
    (tmp_path / "假的.mp4").write_text("not a video")
    with pytest.raises(VideoError, match="打不开这个录像"):
        Video(tmp_path / "假的.mp4")


def test_time_arguments():
    assert [cli.parse_time(x) for x in ("90", "1:30", "1:02:03")] == [90, 90, 3723]
    for bad in ("", "abc", "1:2:3:4", "-5"):
        with pytest.raises(Exception, match="分:秒"):
            cli.parse_time(bad)


@pytest.fixture()
def offline(monkeypatch, zh, en, tmp_path):
    """命令行不联网：名字表用 fixture，图标用随机图案。"""
    monkeypatch.setenv("TFT_KIT_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(cli.Session, "snap", lambda self, lang: {"zh": zh, "en": en}[lang])
    monkeypatch.setattr(cli, "CALIBRATE_FRAMES", 6)

    def load(self, kind, idents):
        return {i: pattern(i, kind == "augments") for i in idents}

    monkeypatch.setattr(IconFiles, "load", load)
    monkeypatch.setattr(IconFiles, "png", lambda self, kind, ident: None)


def test_command_line_from_video_to_page(offline, clip, tmp_path, capsys):
    out = tmp_path / "结果"
    assert cli.main([str(clip), "--out", str(out)]) == 0
    assert {p.name for p in out.iterdir()} == {"对局 1.html", "对局 1.json", "对局 1.readings.jsonl"}
    data = json.loads((out / "对局 1.json").read_text(encoding="utf-8"))
    assert [(r["stage"], r["gold"][0]) for r in data["games"][0]["rounds"]] == [("4-1", 12), ("4-2", 53)]
    assert "4-2" in (out / "对局 1.html").read_text(encoding="utf-8")
    assert "存好了" in capsys.readouterr().out

    # 认过一遍的，直接用读数重新出网页
    again = tmp_path / "再来"
    assert cli.main([str(out / "对局 1.readings.jsonl"), "--out", str(again)]) == 0
    assert (again / "对局 1.json").read_text(encoding="utf-8") == (out / "对局 1.json").read_text(encoding="utf-8")


def test_command_line_check_pictures(offline, clip, tmp_path, capsys):
    assert cli.main([str(clip), "--check", "--out", str(tmp_path)]) == 0
    assert list(tmp_path.glob("对局 1_核对_*.png"))
    said = capsys.readouterr().out
    assert re.search("底部那一条偏移 6[678] 像素", said) and "金币" in said


def test_command_line_errors(offline, tmp_path, capsys):
    assert cli.main([str(tmp_path / "没有.mp4")]) == 2
    (tmp_path / "x.readings.jsonl").write_text("[]", encoding="utf-8")
    assert cli.main([str(tmp_path / "x.readings.jsonl")]) == 2
    assert "错误" in capsys.readouterr().err


def test_saved_readings_come_back_the_same(tmp_path):
    rows = [Reading(0.0, "stage", "2-1"), Reading(1.5, "shop", ["a", "", None, "b", "c"]), Reading(2.0, "choice", None)]
    cli.save_readings(tmp_path / "a.readings.jsonl", rows, {"end": 3, "video": "录像.mp4"})
    assert cli.load_readings(tmp_path / "a.readings.jsonl") == (rows, {"end": 3, "video": "录像.mp4"})


def test_empty_panel_is_not_drawn():
    assert TraitPanel(()).rows == () and H.TRAIT_ROWS == 9
