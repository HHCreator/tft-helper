"""录像识别：从画面上读东西。画面是照着真实位置画出来的（见 vod_fake.py），文字识别是真的跑。"""

from __future__ import annotations

import argparse
import copy
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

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
from tft_helper.vod import reader as R
from tft_helper.vod import store
from tft_helper.vod.align import Ruler
from tft_helper.vod.board import TraitPanel
from tft_helper.vod.debug import GREEN, annotate, describe, values
from tft_helper.vod.foes import foes
from tft_helper.vod.game import build
from tft_helper.vod.hud import STRAIGHT, Frame, Hud, Place, find_bar, settle_bar
from tft_helper.vod.icons import RESULT_FACE, TEAM_FACE, WORN_ITEM, AugmentIcons, IconFiles, ItemIcons, UnitIcons, bench_name, item_order
from tft_helper.vod.reader import (
    VERSION,
    Choice,
    HudReader,
    Names,
    Reading,
    _count,
    calibrate,
    finished,
    hidden,
    level_of,
    look_at_results_again,
    look_away_again,
    place_of,
    same_name,
    scan,
    stale,
)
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
    faces = {u: pattern(u) for u in zh.units}
    pictures = {i: pattern(i) for i in zh.items}
    return (ItemIcons(pictures), AugmentIcons({a: pattern(a, True) for a in zh.augments}), UnitIcons(faces, RESULT_FACE),
            ItemIcons(pictures, WORN_ITEM), UnitIcons(faces, TEAM_FACE))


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


# ---- 主播把游戏画面缩小、拖动过 -------------------------------------------------


def furthest(a: Place, b: Place) -> float:
    """两种摆法，画面四个角最多差几个像素。"""
    sides = ((H.REF_W, a.dx - b.dx), (H.REF_H, a.dy - b.dy))
    return max(abs((a.zoom - b.zoom) * at + shift) for size, shift in sides for at in (0, size))


@pytest.fixture(scope="module")
def moments(screen) -> list[Screen]:
    """录像里随便抽的几个时刻：平时、装备少了一件、打完时有伤害统计、在看别人、三选一。"""
    team = units("Thresh Jhin Mel Galio KSante")
    return [screen, replace(screen, items=screen.items[:2], gold=12), replace(screen, away="other"),
            replace(screen, team=team, damage=(900, 800, 70)), replace(screen, team=team[:4], stars=(2,), health=(55, 4)),
            replace(screen, away="choice", cards=("DA_InfinityEdge", "DA_GiantSlayer", "DA_Bloodthirster")),
            replace(screen, away="choice", cards=("DA_BeltSmith1", "DA_ClearMind", "DA_EpicRolldown"))]


@pytest.mark.parametrize("place", [Place(0.998, 0, 8), Place(1.004, -3, -6), Place(0.99, 9.6, 5.4)])
def test_a_picture_the_streamer_moved_is_read_the_same(en, text, icons, reader, moments, place):
    plain, moved = Painter(en, 64), Painter(en, 64, place=place, stats_dx=8)
    found = calibrate([Frame(moved(s), t) for t, s in enumerate(moments)], [Names(en)], text, Ruler(icons[0], icons[4]))
    assert found and furthest(found[0].place, place) < 0.7 and found[0].bar_dx == pytest.approx(64, abs=1)
    straight, right = HudReader(Names(en), text, Hud(64), *icons), HudReader(Names(en), text, found[0], *icons)
    assert icons[0].read(Hud(64), Frame(moved(moments[0]))) != moments[0].items == icons[0].read(found[0], Frame(moved(moments[0])))
    for s in moments:
        want = values(Frame(plain(s)), straight)
        assert values(Frame(moved(s)), right) == want
    for k, kind in ((-2, "item"), (-1, "augment")):
        frames = Frame(moved(moments[k])), Frame(plain(moments[k]))
        assert [r.choosing(f) for r, f in zip((right, straight), frames)] == [kind, kind]
        assert right.choice(frames[0], kind) == straight.choice(frames[1], kind) == Choice(kind, moments[k].cards)
    # 核对图上的框也跟着画面走：左上角那块装备栏的框，正好画在挪过的图标外面
    frame = Frame(moved(moments[0]))
    drawn = np.asarray(annotate(frame, right, values(frame, right)))
    x, y = round(place.dx + place.zoom * (H.BENCH_X - 19)), round(place.dy + place.zoom * (H.BENCH_Y0 - 19))
    assert any(tuple(drawn[y + k, x + 10]) == GREEN for k in (-1, 0, 1))


def test_a_straight_picture_is_left_alone(en, text, icons, moments):
    frames = [Frame(Painter(en, 64)(s), t) for t, s in enumerate(moments)]
    ruler = Ruler(icons[0], icons[4])
    hud, _, _ = calibrate(frames, [Names(en)], text, ruler)
    assert hud.place == STRAIGHT and {m.name for m in ruler.marks()} == {"名字条", "装备栏", "伤害统计"}
    # 图标不正好在整数像素上，也要量得准：这里差半个像素，画面另一头就差两三个
    assert max(max(abs(m.dx or 0), abs(m.dy)) for m in ruler.marks()) < 0.15
    assert Ruler().place() == STRAIGHT and Ruler().marks() == []


def test_without_icons_only_the_way_down_is_known(en, screen):
    """装备栏被挡住、一次伤害统计也没看到：只能看商店的名字条往下挪了多少。"""
    ruler, paint = Ruler(), Painter(en, place=Place(1, 0, 6))
    for _ in range(2):
        ruler.look(Frame(paint(screen)), 0.0)
    found = ruler.place()
    assert (found.zoom, found.dx) == (1, 0) and found.dy == pytest.approx(6, abs=0.2)


def test_marks_that_disagree_are_not_used():
    ruler = Ruler()
    for dy in (8.0, 7.8, 8.1, -3.0):
        ruler._add("装备栏", H.BENCH_X, 283.0, 0.0, dy)
    for dy in (-9.0, 2.0, 14.0):                                  # 每次都不一样：不知道是什么
        ruler._add("装备栏", H.BENCH_X, 337.0, 0.0, dy)
    ruler._add("装备栏", H.BENCH_X, 391.0, 0.0, 5.0)               # 只看到一次
    assert [(m.y, m.dy, m.count) for m in ruler.marks()] == [(283.0, 8.0, 3)]
    assert ruler.place() == Place(1, 0, 8)


def test_place_argument():
    assert cli.parse_place("0.998,0,8") == cli.parse_place("0.998，0，8") == Place(0.998, 0, 8)
    for bad in ("", "8", "0.998,0", "0,0,8", "a,b,c"):
        with pytest.raises(argparse.ArgumentTypeError, match="缩放,右移,下移"):
            cli.parse_place(bad)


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


@pytest.mark.parametrize("level, count", [(3, (3, 3)), (6, (2, 6)), (8, (8, 8)), (7, (9, 9)), (8, (8, 10)), (8, (10, 10))])
def test_unit_count_of_any_width(en, reader, screen, level, count):
    """人口到 10 以后字更宽；海克斯和金铲铲冠冕会让人口比等级多。"""
    assert reader.unit_count(Frame(Painter(en)(replace(screen, count=count, level=level))), level) == count


def test_misread_unit_counts_are_dropped_or_mended():
    assert _count("28/8", 8, wide=True) is None and _count("8/8", 8) == (8, 8)      # 宽的框带进了头盔图标
    assert _count("0/1", 8) is None and _count("10/10", 8, wide=True) == (10, 10)   # 窄的框两头都缺
    assert _count("9/19", 9) == (9, 9)                                              # 斜杠多认出一个 1
    assert _count("313", 3) == _count("3313", 3) == (3, 3)                          # 斜杠整个认成 1
    assert _count("313", None) is None and _count("5/6", 8) is None                 # 人口不会比等级小
    assert _count("6/9", None) == (6, 9) and _count("", 5) is None


@pytest.mark.parametrize("stage", ["1-1", "1-3", "1-4", "2-1", "7-7"])
def test_first_stage_is_written_further_right(en, reader, screen, stage):
    assert reader.stage(Frame(Painter(en)(replace(screen, stage=stage)))) == stage


def test_a_guess_is_not_a_stage(reader, monkeypatch):
    """框里没有字的时候，识别也会凑出“12”来，只是很没把握。"""
    frame = Frame(np.zeros((1080, 1920, 3), np.uint8))
    monkeypatch.setattr(reader.text, "texts", lambda crops: [("12", 0.075)] * len(crops))
    assert reader.stage(frame) is None
    monkeypatch.setattr(reader.text, "texts", lambda crops: [("4-2", 0.7)] * len(crops))
    assert reader.stage(frame) == "4-2"


def test_health_when_the_list_turns_into_damage_numbers(en, reader, screen):
    """每回合打完那几秒，自己的血量在最上面，下面是伤害：血量照读，排第几不知道。"""
    read = lambda **change: reader.health(Frame(Painter(en)(replace(screen, **change))))  # noqa: E731
    assert read(health=(62, 3), damage=(675, 429, 31)) == (62, None)
    assert read(health=(62, 1)) == (62, 1)
    assert read(health=(-8, 6)) == (-8, 6) and read(health=(-12, 6), damage=(446, 270)) == (-12, None)
    assert read(health=(0, 8)) == (0, 8)


def test_own_team_is_read_from_the_damage_numbers(en, reader, screen):
    """伤害统计里每行一个头像，边框的颜色说明几星；认不出来的那行空着；平时的玩家列表不会认成英雄。"""
    team = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf Taric")
    read = lambda **change: reader.team(Frame(Painter(en)(replace(screen, **change))))  # noqa: E731
    assert read(team=team, damage=(900, 675, 429), stars=(1, 2, 3)) == [[u, s] for u, s in zip(team, (1, 2, 3, 1, 1, 1, 1, 1, 1))]
    assert read(team=team[:4], stars=(3, 3, 1, 2)) == [[u, s] for u, s in zip(team, (3, 3, 1, 2))]      # 金框有深有浅，深的靠星星认
    assert read(team=("召唤物", *team[:4], "召唤物")) == [["", None], *([u, 1] for u in team[:4])]
    assert read(team=team[:1]) == [[team[0], 1]]
    assert read() == [] and read(health=(62, 1)) == [] and read(damage=(675, 429)) == []
    wide = Frame(Painter(en, width=2560)(replace(screen, team=team[:3])))
    assert [u for u, _ in reader.team(wide)] == list(team[:3])
    for dx in (8, -6):                          # 面板宽窄每个录像不一样，头像跟着左右挪
        narrow = Frame(Painter(en, stats_dx=dx)(replace(screen, team=team[:3], stars=(1, 2, 3))))
        assert reader.hud.team_dxs(narrow) == [dx] and reader.team(narrow) == [[u, s] for u, s in zip(team, (1, 2, 3))]
    # 展开成左右两栏：头像左边隔着一条竖线还有一条底色，更宽，但不是头像旁边那条
    both = Frame(Painter(en, stats_dx=12, two_columns=True)(replace(screen, team=team[:3], stars=(1, 2, 3))))
    assert reader.hud.team_dxs(both) == [12, -12] and reader.team(both) == [[u, s] for u, s in zip(team, (1, 2, 3))]
    assert HudReader(reader.names, reader.text, reader.hud).team(wide) == []         # 图标没下载到


def test_own_augments_move_a_little_on_a_foreign_board(en, reader, screen):
    frame = Frame(Painter(en)(replace(screen, guest=True)))
    assert [ids[0] for ids in reader.augments.read(reader.hud, frame)] == list(screen.augments)


def test_items_below_an_empty_cell_are_still_there(en, reader, screen):
    """刚拖走一件：那一格空着，下面的还在原位。"""
    kept = ("DA_InfinityEdge", "", item("BFSword"), "", item("ChainVest"))
    frame = Frame(Painter(en)(replace(screen, items=kept)))
    assert reader.items.read(reader.hud, frame) == tuple(i for i in kept if i)


def test_more_than_ten_items_open_a_second_column(en, reader, screen):
    """第 11 件起放在右边那一列；整个羁绊栏往右让开，照样认得出。只有一列的时候不会当成两列。"""
    many = tuple(sorted(en.items))[:13]
    seen = [Frame(Painter(en)(replace(screen, items=many[:n]))) for n in (13, 11, 10, 0)]
    assert [reader.hud.two_columns(frame) for frame in seen] == [True, True, False, False]
    assert [len(reader.items.read(reader.hud, frame)) for frame in seen] == [13, 11, 10, 0]
    assert reader.items.read(reader.hud, seen[0])[:10] == reader.items.read(reader.hud, seen[2])
    assert reader.traits(seen[0]) == reader.traits(seen[2]) and reader.traits(seen[0])["missing"] == 0


def test_the_second_column_is_found_without_its_border(en, reader, screen, monkeypatch):
    """窗口小的时候第二列的边框太细，看不清：左边满了、右边第一格是装备，就接着看；羁绊名字全都靠右，就是整栏挪过去了。"""
    many = tuple(sorted(en.items))[:13]
    seen = [Frame(Painter(en)(replace(screen, items=many[:n]))) for n in (13, 11, 10, 0)]
    whole = [(reader.items.read(reader.hud, frame), reader.traits(frame)) for frame in seen]
    monkeypatch.setattr(type(reader.hud), "two_columns", lambda *_: False)
    assert [(reader.items.read(reader.hud, frame), reader.traits(frame)) for frame in seen] == whole
    assert [len(items) for items, _ in whole] == [13, 11, 10, 0]


def test_an_item_half_covered_is_marked_as_unsure(en, zh, reader, screen):
    """鼠标、拖着的装备压着一点：像它，但是没把握。压得多了就认不出来。"""
    def read(covered: int) -> tuple[str, ...]:
        image = Painter(en)(screen).copy()
        x, y = round(H.BENCH_X) - 19, round(H.BENCH_Y0 + H.BENCH_PITCH) - 19
        image[y:y + 38, x:x + covered] = 200
        return reader.items.read(reader.hud, Frame(image))

    sword, gloves, edge = screen.items
    assert read(0) == (sword, gloves, edge) and read(16) == (sword, "?" + gloves, edge) and read(24) == (sword, "", edge)
    assert [bench_name(i, zh.name) for i in read(16)[:2]] == ["暴风大剑", "拳套?"] and bench_name("", zh.name) == ""


def test_dimmed_screen_is_not_read(en, reader, screen):
    """打开阵容规划器时整个画面变暗：颜色都变了，当成看不见。"""
    paint = Painter(en)
    assert not reader.hud.bar_visible(Frame(paint(replace(screen, dim=True))))
    lit = Frame(paint(replace(screen, lit=(0, 1, 2, 3))))
    assert reader.hud.bar_visible(lit) and reader.hud.shop_costs(lit) == (3, 3, 4, 1, 0)      # 带高亮的卡照样认得出几费


def test_a_card_being_dragged_is_known_by_its_name(en, reader, screen):
    """按住一张带高亮的三费牌往外拖，整张暗一半，名字条像一费的颜色：名字一字不差，就信名字。"""
    image = Painter(en)(replace(screen, shop=(*units("KSante Draven Yone Taric"), ""), lit=(0,))).copy()
    x = round(H.SHOP_X0)
    image[860:, x:x + round(H.CARD_W)] = image[860:, x:x + round(H.CARD_W)] // 2
    frame = Frame(image)
    costs = reader.hud.shop_costs(frame)
    assert costs == (1, 3, 4, 1, 0) and reader.shop_names(frame, costs) == [*units("KSante Draven Yone Taric"), ""]


@pytest.mark.parametrize("place", [1, 2, 3, 6, 8])
def test_final_place_and_final_board(en, reader, screen, place):
    paint = Painter(en)
    board = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf Taric Zac")
    assert reader.result(Frame(paint(replace(screen, away="out", place=place)))) == {"place": place}
    worn = (("DA_InfinityEdge", "DA_LastWhisper", "DA_Deathblade"), ("DA_SunfireCape",), (), ("DA_BlueBuff", item("RecurveBow")))
    seen = reader.result(Frame(paint(replace(screen, away="result", place=place, final=board, worn=worn, stars=(3, 2, 2)))))
    assert (seen["place"], seen["units"], seen["more"]) == (place, list(board[:7]), 3)
    assert seen["items"] == [list(w) for w in worn] + [[]] * 3 and seen["stars"] == [3, 2, 2, 1, 1, 1, 1]
    few = reader.result(Frame(paint(replace(screen, away="result", place=place, final=board[:5]))))
    assert few == {"place": place, "units": list(board[:5]), "more": 0, "stars": [1] * 5, "items": [[]] * 5}
    assert reader.result(Frame(paint(screen))) is None


def test_the_last_page_can_be_drawn_smaller(en, reader, screen):
    """有的录像里整页结算朝左上角缩小了，每局缩多少还不一样，左上角写第几名的字不一定跟着缩：看头像在哪儿对得上。"""
    fresh = HudReader(reader.names, reader.text, reader.hud, units=reader.units, worn=reader.worn)
    board = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf Taric Zac")
    worn = (("DA_InfinityEdge", "DA_LastWhisper", "DA_Deathblade"), ("DA_SunfireCape",), (), ("DA_BlueBuff", item("RecurveBow")))
    for t, place, size, whole in ((0, 4, 0.9375, False), (1000, 8, 0.855, False), (2000, 1, 0.9375, False), (3000, 6, 0.643, True), (4000, 2, 1.0, True)):
        paint = Painter(en, page=size, page_title=whole)
        seen = fresh.result(Frame(paint(replace(screen, away="result", place=place, final=board, worn=worn, stars=(3, 2, 2))), t))
        assert (seen["place"], seen["units"], seen["stars"]) == (place, list(board[:7]), [3, 2, 2, 1, 1, 1, 1]) and abs(fresh._size - size) < 0.002
        if size > 0.8:                      # 再小的话，头像下面的装备只剩十几个像素，不一定都认得出
            assert seen["items"] == [list(w) for w in worn] + [[]] * 3 and seen["more"] == 3


@pytest.mark.parametrize("size", [1.0, 0.948, 0.855, 0.668])
def test_place_is_the_golden_row_when_the_title_is_covered(en, reader, screen, size):
    """主播自己的战绩卡压住了左上角写的第几名：只有自己那一行的底是金色的，在第几行就是第几名。棋盘上、大字的画面上没有这样的一行。"""
    board, worn = units("Thresh Jhin Mel Galio KSante"), (("DA_InfinityEdge", "DA_LastWhisper"), ("DA_SunfireCape",))
    paint, plain = (Painter(en, page=size, page_title=False, card=card) for card in (True, False))
    for place in (1, 4, 8):
        fresh = HudReader(reader.names, reader.text, reader.hud, units=reader.units, worn=reader.worn)
        page = replace(screen, away="result", place=place, final=board, stars=(2, 3), worn=worn)
        seen = fresh.result(Frame(paint(page)))
        assert (seen["place"], seen["units"], seen["stars"]) == (place, list(board), [2, 3, 1, 1, 1])
        assert fresh.result(Frame(plain(page), 1.0)) == seen
    for other in (screen, replace(screen, away="other"), replace(screen, away="lobby")):
        assert reader.result(Frame(paint(other))) is None
    empty = replace(screen, away="result", place=4)                    # 一个英雄都没有的那一行认不出是不是结算页
    assert HudReader(reader.names, reader.text, reader.hud, units=reader.units).result(Frame(paint(empty))) is None


def test_a_golden_row_while_still_fighting_is_not_the_last_page(en, reader, screen):
    """还在打的画面缩小了看，也会碰巧有一行是金的、有几格像谁：两格认不出的、一共才四格的不算，还写着回合号的也不算。"""
    paint = Painter(en, page=0.668, page_title=False, card=True)

    def seen(names: str, stage: bool = False) -> int | None:
        image = np.array(paint(replace(screen, away="result", place=8, final=tuple(unit(n) for n in names.split()))))
        if stage:
            x0, y0, x1, y1 = (round(v) for v in reader.hud.where(Frame(image), H.STAGE))
            image[y0:y1, x0:x1] = Painter(en)(screen)[y0:y1, x0:x1]
        found = HudReader(reader.names, reader.text, reader.hud, units=reader.units).result(Frame(image))
        return found and found["place"]

    assert seen("Thresh Jhin 谁 Mel Galio") == 8 and seen("Thresh Jhin 谁 Mel 谁 Galio") is seen("Thresh Jhin 谁 Mel") is None
    assert seen("Thresh Jhin Mel Galio KSante") == 8 and seen("Thresh Jhin Mel Galio KSante", stage=True) is None


def test_a_page_without_faces_is_not_searched_again_and_again(en, reader, screen, monkeypatch):
    """左上角写着第几名，下面却没有认得出的头像（还在淡入、切到了别的页）：试遍各种大小很慢，一次比一次隔得久。"""
    fresh = HudReader(reader.names, reader.text, reader.hud, units=reader.units)
    blank, full = (Painter(en)(replace(screen, away="result", place=8, final=board)) for board in ((), units("Thresh Jhin Mel Galio")))
    tries, score = [], fresh.units.score
    monkeypatch.setattr(fresh.units, "score", lambda hud, frame, spots: tries.append(frame.t) or score(hud, frame, spots))
    page = lambda t, image=blank: fresh.result(Frame(image, t))  # noqa: E731
    assert [page(t) for t in (0, 0.4, 0.8, 1.6, 2, 3, 5, 8)] == [{"place": 8}] * 8 and sorted(set(tries)) == [0, 0.8, 2, 5]
    assert page(8.4, full)["units"] == list(units("Thresh Jhin Mel Galio"))        # 大小和上次一样的，随时都认得出
    assert page(400) == {"place": 8} and max(tries) == 400                        # 另一局的，重新算


def test_the_size_is_measured_again_when_the_page_has_settled(en, reader, screen):
    """第一眼是页面滑进来的时候看的，大小量偏了一点，右边几格认不出来：停稳以后有头像却认不出来的，就在附近再试一遍。"""
    fresh = HudReader(reader.names, reader.text, reader.hud, units=reader.units)
    board = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf")
    seen = lambda t, size: fresh.result(Frame(Painter(en, page=size)(replace(screen, away="result", place=3, final=board)), t))["units"]  # noqa: E731
    assert seen(0, 0.673) == list(board) and abs(fresh._size - 0.673) < 0.002
    assert seen(0.8, 0.668) == list(board) and abs(fresh._size - 0.668) < 0.002


def test_a_page_measured_a_little_off_is_measured_again(en, reader, screen):
    """大小只偏一点，头像都认得出，越往下的几行星星和装备却对不上：每看一眼都再量准一点。"""
    fresh = HudReader(reader.names, reader.text, reader.hud, units=reader.units, worn=reader.worn)
    board, worn = units("Thresh Jhin Mel Galio KSante Nasus Lucian Olaf"), (("DA_InfinityEdge", "DA_LastWhisper", "DA_Deathblade"), ("DA_SunfireCape",))
    frame = Frame(Painter(en, page=0.75)(replace(screen, away="result", place=7, final=board, worn=worn, stars=(2,) * 8)), 1)
    fresh._size, fresh._paged = 0.7535, 0.5
    blurred = fresh.hud.zoomed(fresh._size)
    y = H.RESULT_Y0 + 6 * H.RESULT_ROW
    assert [fresh.units.match(blurred, frame, x, y) for x in R.RESULT_XS[:8]] == list(board)       # 头像都认得出，所以以前不再量了
    seen = fresh.result(frame)
    assert abs(fresh._size - 0.75) < 0.001 and (seen["units"], seen["stars"]) == (list(board), [2] * 8)
    assert seen["items"][:2] == [list(w) for w in worn]


def test_an_empty_slot_is_not_a_champion(en, reader, screen):
    """空格子透出后面的草地，颜色起伏很小，也会凑巧像某个英雄：起伏太小的不认。"""
    board = units("Thresh Jhin Mel Galio")
    image = Painter(en)(replace(screen, away="result", place=1, final=board)).copy()
    x, y = (round(v) for v in (R.RESULT_XS[4], H.RESULT_Y0))
    thresh = image[y - 31:y + 31, round(R.RESULT_XS[0]) - 31:round(R.RESULT_XS[0]) + 31].astype(np.float32)
    image[y - 31:y + 31, x - 31:x + 31] = (60 + (thresh - thresh.mean()) * 0.2).astype(np.uint8)       # 淡淡的一张锤石
    frame = Frame(image)
    assert reader.units.match(reader.hud, frame, R.RESULT_XS[0], H.RESULT_Y0) == board[0] and not reader.units.drawn(reader.hud, frame, x, y)
    loose = copy.copy(reader.units)
    loose.face = replace(RESULT_FACE, rough=0.0)
    assert loose.match(reader.hud, frame, x, y) == board[0]                                            # 光看分数是像的
    assert reader.result(frame)["units"] == list(board)


def test_a_dim_recording(en, reader, screen):
    """录像整个偏暗：伤害统计照样看得见，最上面那行是自己的血量，不是排第一。"""
    team, dim = units("Thresh Jhin Mel Galio KSante"), Painter(en, dim=0.74)
    frame = Frame(dim(replace(screen, team=team, stars=(1, 2, 2), health=(62, 3), damage=(1, 1, 1))))
    assert reader.hud.bar_visible(frame) and reader.hud.team_dxs(frame) == [0]
    assert [unit for unit, _ in reader.team(frame)] == list(team) and reader.health(frame) == (62, None)
    calm = Frame(dim(replace(screen, health=(62, 1))))
    assert reader.team(calm) == [] and reader.health(calm) == (62, 1)


def test_a_browser_tab_is_not_a_round():
    """切去看网页：标签上写着“(41) 某某的频道”，正好落在回合数的框里。"""
    said = lambda text: HudReader(None, SimpleNamespace(texts=lambda crops: [(text, 0.9)] * len(crops)), Hud()).stage(Frame(np.zeros((1080, 1920, 3), np.uint8)))  # noqa: E731
    assert [said(text) for text in ("4-1", "41", "D 4-1", "(41)", "D (41)")] == ["4-1", "4-1", "4-1", None, None]


def test_place_is_read_in_both_languages():
    assert [place_of(x) for x in ("6THPLACE", "1ST PLACE", "ISTPLACE", "3RD PLACE.", "第六名", "第 2 名")] == [6, 1, 1, 3, 6, 2]
    assert [place_of(x) for x in ("", "PLACE", "9TH PLACE", "6/6", "第九名", "REPLACE")] == [None] * 6


def test_the_one_in_a_blurred_lvl_is_not_the_level():
    """画面糊的时候 Lvl. 读成 Lv1.：那个 1 不是等级。"""
    assert [level_of(x) for x in ("Lvl. 6", "Lvl.10", "6级", "10 级", "Lv1. 7", "LvI.5", "Lv13", "lvl 1")] == [6, 10, 6, 10, 7, 5, 3, 1]
    assert [level_of(x) for x in ("", "Lvl.", "Lv1", "Lv1.", "级", "Lvl. 47")] == [None] * 6


def test_characters_sharing_one_picture_are_not_a_tie():
    """同一个英雄的几种形态共用一张头像：算认出来了，给编号排在前面的那个。"""
    bank = UnitIcons({"b": pattern("x"), "a": pattern("x"), "c": pattern("y")})
    import cv2

    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[100:162, 200:262] = cv2.resize(pattern("x")[..., :3], (62, 62), interpolation=cv2.INTER_AREA)
    assert bank.match(Hud(), Frame(frame), 231, 131) == "a" and bank.match(Hud(), Frame(frame), 900, 500) is None
    assert UnitIcons({}).match(Hud(), Frame(frame), 231, 131) is None


def test_the_small_count_is_read_where_it_should_be(en, text, screen, table):
    """没激活的羁绊下面那行“2/3”字太小，整栏一起找字时常常找不到：照位置裁出来再认一次。"""
    shown = trait_panel(units("Olaf Swain Annie Ekko Evelynn Gragas"), en, table)
    needs = [row.count for row in shown.rows if not row.active and en.traits[row.trait].breakpoints[0] > 2]
    blind = SimpleNamespace(lines=lambda image: [line for line in text.lines(image) if "/" not in line.text], texts=text.texts, numbers=text.numbers)
    seen = HudReader(Names(en), blind).traits(Frame(Painter(en)(replace(screen, panel=shown))))
    assert {1, 2} == set(needs) and [tuple(row) for row in seen["rows"]] == [(row.trait, row.count, row.active) for row in shown.rows]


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
    """三选一的海克斯在画面中间，选装备的面板从底部滑上来；一件都没认出来不算看清了。"""
    paint = Painter(en)
    cards = ("DA_BeltSmith1", "DA_EpicRolldown", "DA_TheTraitTree")
    frame = Frame(paint(replace(screen, away="choice", cards=cards)))
    assert reader.choosing(frame) == "augment" and reader.choice(frame, "augment") == Choice("augment", cards)
    for things in (("DA_InfinityEdge", "DA_GiantSlayer", "DA_Bloodthirster"),
                   (item("BFSword"), item("ChainVest"), item("SparringGloves"), item("NegatronCloak"))):
        frame = Frame(paint(replace(screen, away="choice", cards=things)))
        assert not reader.hud.bar_visible(frame) and reader.choosing(frame) == "item"
        assert reader.choice(frame, "item") == Choice("item", things)
    assert not reader.choosing(Frame(paint(screen))) and reader.choice(Frame(paint(screen)), "item") is None


def test_blank_picture_reads_as_nothing(reader):
    frame = Frame(np.zeros((1080, 1920, 3), np.uint8))
    assert reader.stage(frame) is None and reader.gold(frame) is None and reader.traits(frame) is None
    assert reader.health(frame) is None and reader.unit_count(frame) is None and not reader.choosing(frame)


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
    frame = Frame(Painter(en)(replace(screen, team=units("Thresh Jhin"), stars=(2, 1))), 125.0)
    assert "伤害统计里有 锤石 2 星，烬 1 星" in describe(frame, values(frame, reader), zh)
    frame = Frame(Painter(en)(replace(screen, away="other", who=1, theirs=screen.panel)))
    assert re.search("点开了玩家列表里高 20[34] 的那一行", describe(frame, values(frame, reader), zh))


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


@pytest.fixture(scope="module")
def watched(en, text, icons, recorded):
    """上面那一段一口气认完：(录像, 怎么再做一个 HudReader, 读数)。"""
    video = FakeVideo(recorded.steps, Painter(en, 67))
    hud, names, _ = calibrate([video.frame(t) for t in (0.5, 1.5, 8)], [Names(en)], text)
    fresh = lambda: HudReader(names, text, hud, *icons)  # noqa: E731
    return video, fresh, scan(video, fresh())


def in_pieces(video, fresh, path, every):
    """每看 every 帧就断一次：认到哪了存成文件，再读回来，换一个新的 HudReader 接着认。返回 (读数, 断了几次)。"""
    begun, stops = None, 0
    while True:
        left = [every]

        def keep(now):
            left[0] -= 1
            if not left[0]:
                store.save_readings(path, now.readings, {"t": now.t, "state": now.state})
                raise KeyboardInterrupt

        video.start = begun.t if begun else 0.0
        try:
            return scan(video, fresh(), begun=begun, keep=keep), stops
        except KeyboardInterrupt:
            (begun, _), stops = store.load_halfway(path, {}), stops + 1
        finally:
            video.start = 0.0


def test_when_it_is_slow_the_shop_comes_first(en, screen, reader, monkeypatch):
    """正在打的对局：电脑一忙，每样东西都要看很久。回合数、商店、金币每一眼都看，别的一眼只看一样，轮着来，一样都不落下。认录像时一眼看全。"""
    clock = [0.0]

    def slowly(real):
        def read(*args, **more):
            clock[0] += 0.3
            return real(*args, **more)
        return read

    for name in ("level", "unit_count", "traits", "health"):
        monkeypatch.setattr(reader, name, slowly(getattr(reader, name)))
    paint = Painter(en)
    frames = [paint(replace(screen, gold=gold, shop=shop)) for gold, shop in ((53, screen.shop), (50, ("", *screen.shop[1:])))]

    def looks(**how) -> list[set[str]]:
        out, times = [], 8
        scanner = R.Scanner(reader, lambda r: out[-1].add(r.kind), clock=lambda: clock[0], **how)
        for k in range(times):
            out.append(set())
            scanner.feed(Frame(frames[k % 2], 0.9 * k))
        return out

    whole, *_ = looks()
    first, *later = looks(budget=0.15)
    assert whole == {"stage", "bar", "shop", "gold", "level", "xp", "units", "traits", "items", "augments", "health"}
    assert first == {"stage", "bar", "shop", "gold", "level", "xp"}                          # 一样就超了，剩下的留到后面
    assert all({"shop", "gold"} <= look for look in later) and set().union(first, *later) == whole
    assert all(len(look - {"shop", "gold", "xp"}) <= 3 for look in later)


def test_stopping_and_going_on_reads_the_same(watched, tmp_path):
    video, fresh, readings = watched
    again, stops = in_pieces(video, fresh, tmp_path / "对局.readings.part", 23)
    assert again == readings and stops > 5


def test_a_whole_recording(watched, zh, table):
    video, _, readings = watched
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


def test_the_end_of_a_game_and_the_start_of_the_next(en, zh, table, text, icons):
    """打输、出局、结算、下一局：名次和最后的棋盘来自结算页，出局以后跳出来的回合不算，下一局从头记。"""
    board = "Thresh Jhin Mel Galio KSante Nasus Lucian Olaf Taric Zac"
    g = Script(en, table, extra=2, stage="4-7", level=8, xp=(2, 68), gold=20, health=(24, 6),
               shop=units("Senna Draven Yone Taric Sett"))
    g.board(board, 3).board(board, 3, fight=True)
    g.wait(3, damage=(675, 429, 270), team=units(board)[1:], stars=(2,))   # 打完：右边是伤害统计，最多 9 行
    g.board(board, 2, stage="5-1", gold=22).board(board, 3, damage=(), team=()).board(board, 3, fight=True)
    g.wait(2.4, damage=(446, 270), away="other", health=(-8, 6)).wait(3, damage=())
    g.wait(3, away="out", place=6).wait(3, stage="5-2", health=(0, 6))
    g.wait(2, away="result", final=units(board))
    g.extra = 0
    g.board("Olaf Taric", 7, away="", stage="1-2", level=3, gold=3, health=(100, 1), shop=units("Sett Nasus Varus Kennen Elise"))
    g.board("Olaf Taric", 4, stage="1-3", gold=4)
    video = FakeVideo(g.steps, Painter(en))
    readings = scan(video, HudReader(Names(en), text, Hud(), *icons))
    first, second = build(readings, zh, table, video.duration)
    assert [r.stage for r in first.rounds] == ["4-7", "5-1"] and [r.stage for r in second.rounds] == ["1-2", "1-3"]
    assert (first.place, first.final) == (6, units(board)[:7]) and second.place is None
    assert [r.rank for r in first.rounds] == [6, 6] and [r.size for r in first.rounds] == [10, 10]
    before = first.rounds[0].board    # 伤害统计里看到了 9 个，剩下一个由羁绊栏补上；下一回合开头还开着的不算下一回合的
    assert set(before.seen) == set(units(board)[1:]) and set(before.units) == set(units(board)) and before.agrees
    assert tuple(first.rounds[0].fought) == units(board)[1:] and first.rounds[0].stars[unit("Jhin")] == 2
    last = first.rounds[-1]           # 没看过他买牌，羁绊一样的分不清；结算页上露脸的 7 个一定要在
    assert set(first.final) <= set(last.board.units) and len(last.board.units) == 10 and last.unseen == 0
    assert second.rounds[0].gold_start == 3 and second.rounds[0].health == 100 and second.rounds[0].level == 3


def test_a_number_in_the_lobby_is_not_health(en, zh, table, text, icons):
    """打赢以后很快回了大厅：没有回合数了，右边碰巧像血量的数字不去认。结算页上的字小一些、靠左一些，名次照样认得出。"""
    g = Script(en, table, stage="6-2", level=8, xp=(2, 68), gold=20, health=(38, 1), shop=units("Senna Draven Yone Taric Sett"))
    g.board("Thresh Jhin Mel Galio", 4).wait(2, away="other", health=(31, 2))
    leave = FakeVideo([*g.steps, (12, replace(g.now, away="lobby", health=(0, 5)))], Painter(en))
    reader = HudReader(Names(en), text, Hud(), *icons)
    assert [r.value for r in scan(leave, reader) if r.kind == "health"] == [[38, 1], [31, 2]]

    stay = FakeVideo([*g.steps, (3, replace(g.now, away="result", place=1)), (9, replace(g.now, away="lobby", health=(0, 5)))],
                     Painter(en, page=0.643))
    readings = scan(stay, reader)
    assert [r.value for r in readings if r.kind == "result"] == [{"place": 1}]
    (game,) = build(readings, zh, table, stay.duration)
    assert (game.place, game.last_rank, game.over) == (1, 2, True)


@pytest.mark.parametrize("place", [1, 5])
def test_the_place_is_seen_even_if_it_only_flashes(en, text, icons, place):
    """打完马上点了退出：第几名的大字只亮 0.6 秒，前后都没有别的写着第几名。不管正好在哪一眼中间亮，都看得到。"""
    g = Script(en, table=None, stage="6-2", level=8, gold=20, health=(38, place), shop=units("Senna Draven Yone Taric Sett"))
    for late in (0, 0.1, 0.2, 0.3):
        g.steps.clear()
        g.wait(1, away="").wait(3 + late, away="other").wait(0.6, away="out", place=place).wait(4, away="lobby")
        readings = scan(FakeVideo(g.steps, Painter(en)), HudReader(Names(en), text, Hud(), *icons))
        assert [r.value for r in readings if r.kind == "result"] == [{"place": place}]


def test_the_last_page_fading_out_does_not_count(en, zh, table, text, icons, tmp_path):
    """结算页淡出的时候头像还认得出，星星和装备已经看不清了：照看得最清楚的那一眼。看结算页的时候断了，接着认也一样。"""
    board, worn = units("Thresh Jhin Mel Galio KSante"), (("DA_InfinityEdge", "DA_LastWhisper"), ("DA_SunfireCape",))
    g = Script(en, table, stage="5-6", level=8, xp=(2, 68), gold=20, health=(6, 5), shop=units("Senna Draven Yone Taric Sett"))
    g.board("Thresh Jhin Mel Galio KSante", 4).wait(2, away="other", health=(-4, 6)).wait(2, away="out", place=6)
    g.wait(3, away="result", final=board, stars=(2, 2, 3), worn=worn).wait(2, stars=(), worn=())
    video, fresh = FakeVideo(g.steps, Painter(en, page=0.855, page_title=False)), lambda: HudReader(Names(en), text, Hud(), *icons)
    readings = scan(video, fresh())
    assert in_pieces(video, fresh, tmp_path / "对局.readings.part", 3)[0] == readings
    assert [(r.value["place"], r.value.get("stars")) for r in readings if r.kind == "result"] == [(6, None), (6, [2, 2, 3, 1, 1])]
    (game,) = build(readings, zh, table, video.duration)
    assert game.final_board == tuple(zip(board, (2, 2, 3, 1, 1), (*worn, (), (), ())))
    assert game.carriers == (unit("Thresh"),)


def test_the_bench_is_read_while_the_item_panel_is_open(en, zh, table, text, icons):
    """选装备的面板只盖住商店：开着时重铸出来的那件，关上以后不会当成选的。"""
    cards = tuple(item(i) for i in ("BFSword", "GiantsBelt", "ChainVest"))
    g = Script(en, table, stage="5-1", level=8, xp=(2, 68), gold=20, health=(38, 1), shop=units("Senna Draven Yone Taric Sett"),
               items=(item("SparringGloves"),))
    g.board("Thresh Jhin Mel Galio", 4).wait(2, away="choice", cards=cards).wait(3, items=(item("GiantsBelt"),))
    g.wait(4, away="", items=(item("GiantsBelt"), item("ChainVest")))
    video = FakeVideo(g.steps, Painter(en))
    (game,) = build(scan(video, HudReader(Names(en), text, Hud(), *icons)), zh, table, video.duration)
    assert [(p.kind, p.last, p.picked) for p in game.picks] == [("item", cards, item("ChainVest"))]


# ---- 看别人的棋盘 ------------------------------------------------------------


def test_whose_row_is_lit_up(en, reader, screen, table):
    """点开了谁，照屏幕最右边的三角认，和他那一行一样高。自己的棋盘、选秀、选东西、伤害统计、打完了的画面上都没有。"""
    paint, look = Painter(en), replace(screen, away="other", theirs=trait_panel(units("Olaf Taric Nasus"), en, table))
    rows = [203 + 80 * k for k in range(8) if k != 2]                     # 自己排第 3
    assert [reader.looking_at(Frame(paint(replace(look, who=who)))) for who in range(1, 8)] == pytest.approx(rows, abs=2)
    small = Image.fromarray(Painter(en, width=1728)(replace(look, who=5))).resize((1440, 900), Image.LANCZOS)      # 16:10 的小窗口
    assert reader.looking_at(Frame(np.asarray(small))) == pytest.approx(rows[4], abs=2)
    for zoom, dx in ((.998, 0), (1.002, -1), (1, 2.4)):                    # 量画面的摆放时差了一点点，右边的东西就偏几个像素
        assert HudReader(Names(en), reader.text, Hud(0, Place(zoom, dx))).looking_at(Frame(paint(replace(look, who=5)))) == pytest.approx(rows[4], abs=3)
    others = [screen, look, replace(screen, away="choice", cards=("DA_BeltSmith1", "DA_ClearMind", "DA_EpicRolldown")),
              replace(screen, away="choice", cards=("DA_InfinityEdge", "DA_GiantSlayer")), replace(screen, team=units("Thresh Jhin"), damage=(446, 270)),
              replace(screen, away="out", place=6), replace(screen, away="result", place=6, final=units("Thresh Jhin Mel")), replace(screen, away="lobby")]
    assert [reader.looking_at(Frame(paint(s))) for s in others] == [None] * len(others)


def test_a_name_is_told_by_its_shape(en, reader, screen, table):
    """名字只量多宽、墨怎么分，不去认写的是什么：同一个人换了行还是一样，和别人的都不一样。"""
    paint, look = Painter(en), replace(screen, away="other", theirs=trait_panel(units("Olaf Taric Nasus"), en, table))
    shape = lambda s: reader.name_shape(Frame(paint(s)), reader.looking_at(Frame(paint(s))))  # noqa: E731
    first = {who: shape(replace(look, who=who)) for who in range(1, 8)}
    assert all(len(name) == 11 and sum(name[1:]) == pytest.approx(1, abs=.001) for name in first.values())
    for who in range(1, 8):
        moved = shape(replace(look, who=who, order=(4, 7, 1, 6, 2, 5, 3), pointer=True))
        assert [other for other in first if same_name(first[other], moved)] == [who]
    bright = paint(replace(look, who=2)).copy()
    y, plain = reader.looking_at(Frame(bright)), first[2]
    bright[round(y) - 13:round(y) + 13, 1660:1684] = 200                    # 名字短的，左边露出底板外面的亮背景
    assert same_name(plain, reader.name_shape(Frame(bright), y))
    assert reader.name_shape(Frame(np.zeros_like(bright)), y) is None and not same_name(None, plain) and not same_name(None, None)


@pytest.fixture(scope="module")
def scouting(en, table):
    """点着看了四个人，其中两个的小小英雄一样；下一回合玩家列表换了顺序，又看了一眼第一个人，他多上了一个，这次鼠标压在他头像上。

    接着看和他小小英雄一样的那个，场上变得像他了；再看另一个，看着看着掉了血、换到别的行，场上也全换了。"""
    panel = lambda names: trait_panel(units(names), en, table)  # noqa: E731
    g = Script(en, table, stage="3-2", level=6, xp=(2, 36), gold=30, health=(70, 3), twins=(2, 6), shop=units("Senna Draven Yone Taric Sett"))
    g.board("Olaf Taric Nasus", 3).wait(.3, away="other", who=2, theirs=g.now.panel)                      # 羁绊栏慢了一点才换成他的
    g.wait(.9, theirs=panel("Thresh Jhin Mel")).wait(.7, who=5, theirs=panel("Kennen Annie Lux Ziggs")).wait(.7, who=6, theirs=panel("Lucian KSante"))
    g.wait(.7, who=7, theirs=panel("Zac Sett"))
    g.wait(4, away="", who=0).wait(6, stage="3-3", order=(5, 1, 2, 3, 4, 6, 7)).wait(1.5, away="other", who=2, theirs=panel("Thresh Jhin Mel Galio"), pointer=True)
    g.wait(.9, who=6, theirs=panel("Thresh Jhin Mel"), pointer=False).wait(.9, who=5, theirs=panel("Kennen Annie Lux"))
    g.wait(.9, order=(1, 2, 3, 4, 6, 7, 5), theirs=panel("Nasus Yone"))
    return g.wait(2, away="", who=0)


def test_what_others_play_is_written_down(en, text, icons, scouting, table, tmp_path):
    """每看一个人记一次他的羁绊栏。照头像和名字的样子分是不是同一个人：换了一行还是他，小小英雄一样的两个人也不会当成一个。"""
    video, fresh = FakeVideo(scouting.steps, Painter(en)), lambda: HudReader(Names(en), text, Hud(), *icons)
    readings = scan(video, fresh())
    seen = [r.value for r in readings if r.kind == "foe"]
    assert [v["who"] for v in seen] == [0, 1, 2, 3, 0, 2, 1, 1] and all(v["missing"] == 0 for v in seen)
    board = lambda names: trait_panel(units(names), en, table)  # noqa: E731
    assert [(f.who, f.stage, f.panel) for f in foes(readings)] == [
        (1, "3-3", board("Nasus Yone")), (2, "3-3", board("Thresh Jhin Mel")), (0, "3-3", board("Thresh Jhin Mel Galio")), (3, "3-2", board("Zac Sett"))]
    assert len({str(r.value) for r in readings if r.kind == "traits"}) == 1                              # 别人的不会当成自己的
    assert in_pieces(video, fresh, tmp_path / "对局.readings.part", 5)[0] == readings


# ---- 视频文件和命令行 --------------------------------------------------------


def film(path, paint: Painter, screens, frames: int):
    """每个界面停 frames 帧（一秒 10 帧）的录像。"""
    import cv2

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (1920, 1080))
    if not writer.isOpened():
        pytest.skip("这台机器的 OpenCV 不能写视频")
    for one in screens:
        image = np.ascontiguousarray(paint(one)[..., ::-1])
        for _ in range(frames):
            writer.write(image)
    writer.release()
    return path


@pytest.fixture(scope="module")
def clip(tmp_path_factory, en, screen):
    return film(tmp_path_factory.mktemp("vod") / "对局 1.avi", Painter(en, 67),
                [replace(screen, gold=gold, stage=stage) for gold, stage in ((12, "4-1"), (53, "4-2"))], 35)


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


def test_command_line_goes_on_from_where_it_stopped(offline, clip, tmp_path, capsys, monkeypatch):
    """认到一半被停掉（重启、要打游戏）：再跑一次从那里接着认，不用再对准，读数和一口气认完的一样，认到一半的那份也不留。"""
    whole, out = tmp_path / "一口气", tmp_path / "断过"
    assert cli.main([str(clip), "--out", str(whole)]) == 0
    capsys.readouterr()

    def stop(self, t):
        if t >= 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(store, "KEEP_EVERY", 0.0)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(cli.Progress, "__call__", stop)
        cli.main([str(clip), "--out", str(out)])
    part = out / "对局 1.readings.part"
    assert [p.name for p in out.iterdir()] == [part.name] and "开始认" in capsys.readouterr().err
    kept = part.read_text(encoding="utf-8")

    with monkeypatch.context() as m:
        m.setattr(cli, "calibrate", None)                      # 再对准一次就会出错
        assert cli.main([str(clip), "--out", str(out)]) == 0
    assert "上次认到 0:04 断了，从那里接着认" in capsys.readouterr().err
    name = "对局 1.readings.jsonl"
    assert (out / name).read_text(encoding="utf-8") == (whole / name).read_text(encoding="utf-8")
    assert {p.name for p in out.iterdir()} == {"对局 1.html", "对局 1.json", name}

    # 录像换过了、这次说了画面怎么摆的、文件坏了：从头认
    for change, more in ((('"bytes": ', '"bytes": 1'), []), (("", ""), ["--bar", "67"]), (('"t": ', '"t": x'), [])):
        part.write_text(kept.replace(*change) if change[0] else kept, encoding="utf-8")
        with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
            m.setattr(cli.Progress, "__call__", stop)
            cli.main([str(clip), "--out", str(out), "--again", *more])
        assert "开始认" in capsys.readouterr().err


def test_parts_of_a_recording_are_kept_apart(tmp_path):
    """只看其中一段的，认到一半的另外存。文件一时换不过来的等一等，一直不行才算没存上，不耽误认。"""
    args = lambda *more: cli.build_parser().parse_args(["甲/对局.mp4", *more])  # noqa: E731
    names = [cli.part_of(args().video[0], args(*more)).as_posix() for more in ([], ["--start", "5:00"], ["--end", "90.5"], ["--out", "乙"])]
    assert names == ["甲/对局.readings.part", "甲/对局.300-.readings.part", "甲/对局.0-90.5.readings.part", "乙/对局.readings.part"]


def test_a_file_someone_is_looking_at(tmp_path, monkeypatch):
    """刚写完的文件常常正被杀毒软件看着：等一等再换。一直换不过来，认到一半的那份这次就不存了，原来那份还在。"""
    path, waited, busy = tmp_path / "对局.readings.part", [], [2]
    replace_file = type(path).replace

    def locked(self, target):
        if busy[0]:
            busy[0] -= 1
            raise PermissionError(5, "拒绝访问")
        return replace_file(self, target)

    monkeypatch.setattr(type(path), "replace", locked)
    monkeypatch.setattr(store.time, "sleep", waited.append)
    monkeypatch.setattr(store, "KEEP_EVERY", 0.0)
    keeper = store.Keeper(path, {"bytes": 5})
    first, second = (R.Halfway(t, [Reading(t, "gold", 3)], {"scanner": {}}) for t in (1.0, 2.0))
    keeper(first)
    assert waited == [0.1, 0.5] and store.load_halfway(path, {"bytes": 5}) == (first, {"bytes": 5})
    busy[0] = 99
    keeper(second)
    assert waited == [0.1, 0.5, *store.BUSY] and store.load_halfway(path, {"bytes": 5}) == (first, {"bytes": 5})
    assert store.load_halfway(path, {"bytes": 6}) is None and store.load_halfway(tmp_path / "没有", {}) is None


def test_command_line_check_pictures(offline, clip, tmp_path, capsys):
    assert cli.main([str(clip), "--check", "--out", str(tmp_path)]) == 0
    assert list(tmp_path.glob("对局 1_核对_*.png"))
    said = capsys.readouterr().out
    assert re.search("底部那一条偏移 6[678] 像素", said) and "金币" in said


def test_only_the_frames_that_changed_are_read_again(offline, en, screen, tmp_path, capsys):
    """这一版只改了几星的认法：以前存的读数照时间重看那几帧，别的不动，也不用全部重认。"""
    team = units("Thresh Jhin Mel Galio KSante")
    path = film(tmp_path / "旧的.avi", Painter(en, 67),
                [replace(screen, stage="4-1"), replace(screen, stage="4-1", team=team, stars=(1, 2, 3)), replace(screen, stage="4-2")], 35)
    assert cli.main([str(path)]) == 0
    saved = tmp_path / "旧的.readings.jsonl"
    readings, meta = cli.load_readings(saved)
    shown = [r.value for r in readings if r.kind == "team"]
    assert meta["version"] == VERSION and shown == [[[u, s] for u, s in zip(team, (1, 2, 3, 1, 1))]]

    wrong = [replace(r, value=[[u, 1] for u, _ in r.value]) if r.kind == "team" else replace(r, value=99) if r.kind == "gold" else r
             for r in readings]
    cli.save_readings(saved, [replace(r, t=r.t - 0.25) if r.kind == "team" else r for r in wrong], {**meta, "version": 6})     # 早了一点，还没弹出来
    capsys.readouterr()
    assert cli.main([str(path)]) == 0 and "只重看用得着的那几段" in capsys.readouterr().err
    again, meta = cli.load_readings(saved)
    assert [r.value for r in again if r.kind == "team"] == shown and meta["version"] == VERSION
    assert {r.value for r in again if r.kind == "gold"} == {99}
    assert cli.main([str(path)]) == 0 and "用存下来的读数\n" in capsys.readouterr().err       # 已经是新的了

    # 再旧的什么都改了；录像不在了的也没法重看
    assert stale(VERSION) == () and stale(13) == ("result",) and stale(9) == ("result", "away") and stale(12) == stale(8) == stale(7) == ("away", "result")
    assert stale(6) == ("team", "away", "result") and stale(5) is None
    cli.save_readings(saved, wrong, {**meta, "version": 5})
    assert cli.main([str(path)]) == 0 and "要重认加 --again" in capsys.readouterr().err
    path.unlink()
    cli.save_readings(saved, wrong, {**meta, "version": 6})
    assert cli.main([str(saved)]) == 0 and "要重认加 --again" in capsys.readouterr().err


def test_what_is_seen_while_the_bar_is_gone_is_looked_at_again(offline, en, screen, tmp_path, capsys):
    """选装备、装备栏、第几名的认法改过：旧读数只重看底部那一条看不见的那几段，别的读数不动。"""
    things, forged = ("DA_InfinityEdge", "DA_GiantSlayer", "DA_Bloodthirster"), (*screen.items, item("ChainVest"))
    path = film(tmp_path / "选装备.avi", Painter(en, 67),
                [screen, replace(screen, away="choice", cards=things, items=forged), replace(screen, items=(*forged, "DA_GiantSlayer")),
                 replace(screen, away="other", health=(-3, 6)), replace(screen, away="out", health=(-3, 6), place=6)], 35)
    assert cli.main([str(path)]) == 0
    saved = tmp_path / "选装备.readings.jsonl"
    readings, meta = cli.load_readings(saved)
    values = lambda rows, kind: [r.value for r in rows if r.kind == kind]  # noqa: E731
    seen = [{"kind": "item", "cards": list(things)}, None], [list(screen.items), list(forged), [*forged, "DA_GiantSlayer"]], [{"place": 6}]
    assert tuple(values(readings, kind) for kind in ("choice", "items", "result")) == seen

    # 旧版没认出选了什么、第几名，面板开着时没看装备栏，回了大厅还把别的数字当成血量
    old = [replace(r, value=99) if r.kind == "gold" else r for r in readings
           if r.kind not in ("choice", "result") and not (r.kind == "items" and r.value == list(forged))]
    cli.save_readings(saved, sorted([*old, Reading(16.0, "health", [0, 5])], key=lambda r: r.t), {**meta, "version": 7})
    capsys.readouterr()
    assert cli.main([str(path)]) == 0
    said = capsys.readouterr()
    assert "选装备：" in said.out and "，选了 " in said.out and "最后第 6 名" in said.out and "只重看用得着的那几段" in said.err
    again, meta = cli.load_readings(saved)
    assert tuple(values(again, kind) for kind in ("choice", "items", "result")) == seen and meta["version"] == VERSION
    assert values(again, "health") == [[62, 3], [-3, 6]] and set(values(again, "gold")) == {99}

    rows = [Reading(t, "bar", on) for t, on in ((0, True), (10, False), (20, True), (30, False), (50, True), (60, False), (62, False))]
    assert hidden([*rows[:4], Reading(35, "result", {"place": 6}), *rows[4:]], 70) == [(10, 20), (30, 35), (60, 70)]      # 出局以后不用看


def test_old_readings_are_looked_at_again_for_what_others_play(offline, en, screen, table, tmp_path, capsys):
    """旧版不看别人的羁绊栏：重看购买框看不见的那几段就补得上，两段里的同一个人还是同一个人。"""
    panel = lambda names: trait_panel(units(names), en, table)  # noqa: E731
    look = lambda who, names: replace(screen, away="other", who=who, theirs=panel(names))  # noqa: E731
    path = film(tmp_path / "看别人.avi", Painter(en, 67),
                [screen, look(2, "Thresh Jhin Mel"), look(5, "Kennen Annie Lux"), replace(screen, gold=12), look(2, "Thresh Jhin Mel Galio"), screen], 15)
    assert cli.main([str(path)]) == 0
    saved = tmp_path / "看别人.readings.jsonl"
    readings, meta = cli.load_readings(saved)
    assert [r.value["who"] for r in readings if r.kind == "foe"] == [0, 1, 0]
    cli.save_readings(saved, [r for r in readings if r.kind != "foe"], {**meta, "version": 12})
    capsys.readouterr()
    assert cli.main([str(path)]) == 0 and "只重看用得着的那几段" in capsys.readouterr().err
    again, meta = cli.load_readings(saved)
    assert meta["version"] == VERSION and [r.value for r in again if r.kind == "foe"] == [r.value for r in readings if r.kind == "foe"]
    assert [r for r in again if r.kind != "foe"] == [r for r in readings if r.kind != "foe"]


def test_faces_on_the_last_page_are_looked_for_again(offline, en, screen, tmp_path, capsys):
    """旧版认不出缩小了的结算页：打完以后的那一段重看一遍，把头像补上，别的读数不动。"""
    board = units("Thresh Jhin Mel Galio KSante")
    path = film(tmp_path / "缩小的.avi", Painter(en, 67, page=0.9375, page_title=False),
                [screen, replace(screen, gold=40), replace(screen, away="other", health=(-3, 6)), replace(screen, away="out", place=6),
                 replace(screen, away="result", place=6, final=board, stars=(2, 2)), replace(screen, away="lobby")], 35)
    assert cli.main([str(path)]) == 0
    saved = tmp_path / "缩小的.readings.jsonl"
    readings, meta = cli.load_readings(saved)
    results = lambda rows: [r.value for r in rows if r.kind == "result"]  # noqa: E731
    assert [one.get("units") for one in results(readings)] == [None, list(board)]
    old = [replace(r, value=99) if r.kind == "gold" else r for r in readings if not (r.kind == "result" and "units" in r.value)]
    cli.save_readings(saved, old, {**meta, "version": 9})
    capsys.readouterr()
    assert cli.main([str(path)]) == 0 and "只重看用得着的那几段" in capsys.readouterr().err
    again, meta = cli.load_readings(saved)
    assert results(again) == results(readings) and {r.value for r in again if r.kind == "gold"} == {99} and meta["version"] == VERSION
    cli.save_readings(saved, [r for r in old if r.kind != "result"], {**meta, "version": 12})       # 连第几名都没看到的，也补得上
    assert cli.main([str(path)]) == 0 and results(cli.load_readings(saved)[0]) == results(readings)


def test_every_finished_game_is_looked_at_again():
    """每局打完以后的那一段都再看一遍，看到结算页关掉为止，留看得最清楚的；原来认出来的头像换掉，名次不动。"""
    page = lambda n, items=(): {"place": 3, "units": list("ABCDEFGH"[:n]), "stars": [1] * n, "items": [list(items)] * n, "more": 0}  # noqa: E731
    rows = [Reading(0, "bar", True), Reading(90, "bar", False), Reading(100, "result", {"place": 6}), Reading(105, "result", page(7)),
            Reading(300, "bar", True), Reading(990, "bar", False), Reading(1000, "result", {"place": 3})]
    assert finished(rows, 1500) == [(100, 300), (1000, 1500)] and finished(rows[:3], 280) == [(100, 280)] and finished(rows[:2], 280) == []
    asked, looked = [], []

    def frames(t0, t1):
        asked.append((t0, t1))
        while t0 < t1:
            looked.append(t0)
            t0 = round(t0 + (yield Frame(np.zeros((9, 16, 3), np.uint8), t0)), 2)

    def shown(t):
        if t < 1010:
            return {"place": 6 if t < 300 else 3}
        return page(6) if t < 1012 else page(7, "X") if t < 1015 else page(7) if t < 1016 else None

    again = look_at_results_again(rows, SimpleNamespace(result=lambda frame: shown(frame.t)), 1500, frames)
    assert [r for r in again if r in rows] == [r for r in rows if r.t != 105]
    assert [(r.t > 1000, len(r.value["units"])) for r in again if r not in rows] == [(True, 6), (True, 7)]
    assert asked == [(100, 300), (1000, 1500)] and 1020 < looked[-1] < 1023
    first = look_at_results_again([replace(rows[2], value=page(3))], SimpleNamespace(result=lambda frame: None), 200, frames)
    assert [r.value for r in first] == [{"place": 3}]                       # 头一眼就认出头像的，名次要留着


def test_what_was_true_after_the_gap_is_still_true():
    """重看的那几段里最后看到的和原来的不一样：后面没变就没有再记过，补上原来的，不然会一直当成重看时看到的。"""
    rows = [Reading(0, "bar", True), Reading(0, "items", ["A"]), Reading(0, "health", [50, 3]), Reading(10, "bar", False),
            Reading(12, "health", [44, 4]), Reading(20, "bar", True), Reading(40, "items", ["C"])]

    def again(items, health):
        def frames(t0, t1):
            while t0 < t1:
                t0 += yield Frame(np.zeros((9, 16, 3), np.uint8), t0)

        fake = SimpleNamespace(hud=None, stage=lambda f: "3-1", health=lambda f: health, result=lambda f: None, choosing=lambda f: "item", looking_at=lambda f: None,
                               choice=lambda f, kind: Choice(kind, ("X", "Y")), items=SimpleNamespace(read=lambda hud, f: items))
        fake.finish = fake.result
        seen = [(r.kind, r.t >= 20, r.value) for r in look_away_again(rows, fake, 60, frames) if r.t > 0 and r.kind != "bar"]
        return [row for row in seen if row[0] != "choice"], [row for row in seen if row[0] == "choice"]

    kept, chosen = again(["A", "B"], (44, 4))         # 开着时多了一件，关上时已经用掉了
    assert kept == [("health", False, [44, 4]), ("items", False, ["A", "B"]), ("items", True, ["A"]), ("items", True, ["C"])]
    assert chosen == [("choice", False, {"kind": "item", "cards": ["X", "Y"]}), ("choice", True, None)]
    assert again(["A"], None)[0] == [("health", True, [44, 4]), ("items", True, ["C"])]                       # 这次没看清血量


def test_command_line_puts_a_moved_picture_right(offline, en, screen, tmp_path, capsys):
    """量出来的摆法存在读数里，出核对拼图时照着裁。"""
    place, items = Place(0.998, 0, 8), screen.items
    path = film(tmp_path / "挪过.avi", Painter(en, 67, place=place),
                [replace(screen, stage="4-1"), replace(screen, items=items[:2])], 35)
    assert cli.main([str(path), "--sheet", "1"]) == 0
    assert re.search(r"游戏画面缩放 0\.99[78]\d 倍、右移 -?0\.\d、下移 [78]\.\d 像素", capsys.readouterr().err)
    readings, meta = cli.load_readings(tmp_path / "挪过.readings.jsonl")
    assert furthest(Place(*meta["place"]), place) < 0.7
    assert [r.value for r in readings if r.kind == "items"] == [list(items), list(items[:2])]
    assert len(list(tmp_path.glob("挪过_核对拼图*.png"))) == 1

    assert cli.main([str(path), "--check", "--bar", "67", "--place", "0.998,0,8"]) == 0       # 手动指定的不再量
    said = capsys.readouterr().out
    assert "缩放 0.9980 倍、右移 0.0、下移 8.0 像素" in said and "量到的偏移" not in said
    assert cli.main([str(path), "--check"]) == 0
    assert re.search(r"量到的偏移：.*装备栏（33, 284）右 [+-]0\.\d 下 \+7\.\d", capsys.readouterr().out)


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
