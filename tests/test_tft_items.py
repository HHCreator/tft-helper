"""局内认选装备的面板：名字匹配、从文字识别结果里找一排装备、什么时候才认字。

截图和文字识别都换成假的；最后几个测试用真的 RapidOCR 认画出来的面板（见 pick_fake.py，没装 RapidOCR 时跳过）。
"""

from __future__ import annotations

import pytest
from PIL import Image

import pick_fake
from tft_fake import snap  # noqa: F401  （fixture）
from tft_helper.data.models import Item
from tft_helper.vision import items as I
from tft_helper.vision.augments import AugmentIndex
from tft_helper.vision.items import (
    MIN_GAP_S,
    NAME_Y,
    NOTHING,
    REFRESH_S,
    SETTLE_S,
    SPACING,
    FoundItems,
    ItemIndex,
    ItemPanel,
    detect_items,
    item_band,
)
from tft_helper.vision.ocr import OcrLine
from tft_helper.vision.screen import Diagnosis, GameWindow, Rect
from tft_helper.vision.watcher import (
    HOLD_S,
    IDLE_OCR_S,
    NOTE_BACKGROUND,
    NOTE_LOOKING,
    POLL_S,
    POLL_SHOWING_S,
    AugmentView,
    AugmentWatcher,
    save_capture,
)

H = 1080
BAND = item_band(1920, H)


@pytest.fixture(scope="module")
def index(snap) -> ItemIndex:
    return ItemIndex(snap.items.values(), snap.en_names)


def text(name: str, slot: float, *, dy: float = 0, h: float = 19, dx: float = 0) -> OcrLine:
    """面板上第 slot 张卡（从正中数）的名字，坐标是横带里的像素。"""
    w = 14 * len(name)
    return OcrLine(name, BAND.width / 2 + slot * SPACING * H + dx - w / 2, NAME_Y * H - BAND.top + dy - h / 2, w, h, 0.9)


def row(*names: str) -> list[OcrLine]:
    return [text(n, i - (len(names) - 1) / 2) for i, n in enumerate(names) if n]


def found(lines, index) -> dict[float, str] | None:
    result = detect_items(lines, index, BAND, H)
    return {slot: m.item.name for slot, m in result.cards.items()} if result else None


# ---- 名字 --------------------------------------------------------------------


def test_names_match_in_both_languages(index):
    assert index.match("无尽之刃").item.id == index.match("Infinity Edge").item.id == "DA_InfinityEdge"
    assert index.match("GargoyleStoneplate").item.name == "石像鬼石板甲"       # 空格常常认丢
    match = index.match("lonic Spark")                                       # 录像里真的认错过：I 认成 l
    assert match.item.id == "DA_IonicSpark" and match.score < 1 and match.text == "lonic Spark"
    assert index.match("Evenshraud").item.id == "DA_Evenshroud"
    assert index.match("光明版无尽之刃").item.kind == "radiant" and index.match("Radiant Infinity Edge").item.kind == "radiant"
    assert index.match("Choose One") is None and index.match("选择一个") is None and index.match("") is None


@pytest.mark.parametrize("trait", ["迅击鼓手", "大触打击乐", "音乐制作人", "K/DA", "Swiftstriker", "Beach Pop", "Hitmaker"])
def test_a_trait_name_is_not_its_emblem(index, trait):
    # 商店的卡上写着羁绊名，和纹章只差“纹章”（Emblem）几个字
    assert index.match(trait) is None


# ---- 找一排 ------------------------------------------------------------------


def test_band_is_the_row_of_names_at_the_bottom():
    assert (BAND.left, BAND.top, BAND.width, BAND.height) == (312, 963, 1296, 54)
    wide = item_band(2560, H)            # 带鱼屏：面板还是在正中
    assert wide.left == 632 and wide.width == 1296
    narrow = item_band(1000, H)
    assert narrow.left == 0 and narrow.width == 1000


@pytest.mark.parametrize("names", [
    ("大亨之铠", "投机者之刃", "金币收集者"),
    ("法师纹章", "护卫纹章", "主唱纹章", "舞者纹章"),
    ("莫雷洛秘典", "鬼索的狂暴之刃", "死亡之刃", "狂徒铠甲", "夜之锋刃"),
    ("光明版水银", "光明版饮血剑"),
])
def test_finds_the_row_left_to_right(index, names):
    result = detect_items(reversed(row(*names)), index, BAND, H)
    assert tuple(m.item.name for m in result.cards.values()) == names and result.missing == ()
    assert result.row == pytest.approx(NAME_Y * H - BAND.top)


def test_marks_the_cards_it_could_not_read(index):
    # 整排居中：左边有第几张，右边就也有
    result = detect_items(row("死亡之刃", "饮血剑", ""), index, BAND, H)
    assert list(result.cards) == [-1, 0] and result.missing == (1,)
    # 读到了字、对不上名字的也是一张卡：两头的没认对，中间三张认出来了
    result = detect_items(row("糊成一团", "死亡之刃", "饮血剑", "夜之锋刃", "蓝霸符"), index, BAND, H)
    assert list(result.cards) == [-1, 0, 1, 2] and result.missing == (-2,)
    result = detect_items(row("糊成一团", "死亡之刃", "饮血剑", "看不清楚"), index, BAND, H)
    assert list(result.cards) == [-0.5, 0.5] and result.missing == (-1.5, 1.5)


def test_ignores_item_names_that_are_not_on_a_card(index):
    # 只有一件：不算在选
    assert found([text("死亡之刃", 0)], index) is None
    # 商店五张卡的间距不一样，对不上面板上的位置
    shop = [text(n, 0, dx=(i - 2) * 202 + 60) for i, n in enumerate(("死亡之刃", "饮血剑", "夜之锋刃", "蓝霸符", "红霸符"))]
    assert found(shop, index) is None
    # 合成表里竖着排的一列
    assert found([text("死亡之刃", 1, dy=-20), text("饮血剑", 0, dy=20)], index) is None
    # 一张卡上只算一件，像的那件优先
    assert found([*row("死亡之刃", "饮血剑", "夜之锋刃"), text("死亡之忍", 1)], index) == {-1: "死亡之刃", 0: "饮血剑", 1: "夜之锋刃"}
    assert found([], index) is None


def test_half_a_radiant_name_still_means_the_radiant_one(index):
    # “Radiant” 没认出来，正好剩下普通成装的名字；一次选的都是同一种
    assert found(row("Radiant Bloodthirster", "Infinity Edge", "Blue Buff"), index) == {
        -1: "光明版饮血剑", 0: "光明版无尽之刃", 1: "光明版蓝霸符"}
    assert found(row("Bloodthirster", "Infinity Edge", "Blue Buff"), index) == {-1: "饮血剑", 0: "无尽之刃", 1: "蓝霸符"}
    # 没有光明版的照旧
    assert found(row("光明版饮血剑", "光明版蓝霸符", "金铲铲冠冕"), index) == {-1: "光明版饮血剑", 0: "光明版蓝霸符", 1: "金铲铲冠冕"}


@pytest.mark.parametrize("name", ["离子火花", "Ionic Spark"])
@pytest.mark.parametrize("dy", [-0.011, 0.008])
def test_a_trait_with_the_name_of_an_item_is_not_a_pick(index, name, dy):
    # 商店里相邻两张卡都是“离子火花”羁绊的英雄，离卡片该在的位置只差 0.018 左右（录像里误报过的就是这两张）
    shop = [text(name, 0, dx=0.0175 * H, dy=dy * H), text(name, 1, dx=-0.0182 * H, dy=dy * H)]
    assert found(shop, index) is None
    # 同一个名字出现在哪两张商店卡上，都不会同时对上
    for first in range(5):
        for second in range(first + 1, 5):
            for shift in range(-100, 101, 2):
                lines = [text(name, 0, dx=((i - 2) * 0.1873 + shift / 1000) * H) for i in (first, second)]
                assert found(lines, index) is None


def test_one_choice_is_always_between_different_items_of_the_same_kind(snap):
    # 羁绊名也有和消耗品一样的（安可应援的英文名就是羁绊 Encore）：位置碰巧对上，也凑不出两件
    items = [Item("spark", "离子火花", "craftable"), Item("encore", "Encore", "other"), Item("edge", "无尽之刃", "craftable")]
    index = ItemIndex(items)
    assert found(row("离子火花", "Encore"), index) is None and found(row("离子火花", "离子火花"), index) is None
    assert found(row("离子火花", "无尽之刃"), index) == {-0.5: "离子火花", 0.5: "无尽之刃"}
    # 有一张分错了种类（赛季刚换时常见），不影响别的
    assert found(row("离子火花", "Encore", "无尽之刃"), index) == {-1: "离子火花", 0: "Encore", 1: "无尽之刃"}


# ---- 什么时候认字 ------------------------------------------------------------


class Desk:
    """假的屏幕和文字识别：画面是 pick_fake 画的，读到什么字直接给。"""

    def __init__(self, index: ItemIndex) -> None:
        self.index = index
        self.panel = ItemPanel()
        self.game = Rect(100, 50, 1920, H)
        self.now = 1000.0
        self.lines: list[OcrLine] = []
        self.grabs: list[Rect] = []
        self.reads = 0
        self.shop()

    def shop(self, seed: int = 0) -> None:
        self.image = pick_fake.arena()
        self.image.paste((40 * seed, 200 - 30 * seed, 90), (500, 930, 1400, 1070))
        self.lines = []

    def pick(self, *names: str, slide: float = 0.0) -> None:
        self.image = pick_fake.panel(names, slide=slide)
        self.lines = [OcrLine(l.text, l.x, l.y + slide * H, l.w, l.h, l.score) for l in row(*names)]

    def grab(self, rect: Rect) -> Image.Image:
        self.grabs.append(rect)
        x, y = rect.left - self.game.left, rect.top - self.game.top
        return self.image.crop((x, y, x + rect.width, y + rect.height))

    def read(self, _image: Image.Image) -> list[OcrLine]:
        self.reads += 1
        return list(self.lines)

    def poll(self, after: float = 0.5) -> I.ItemPick:
        self.now += after
        return self.panel.poll(self.game, self.now, self.index, self.grab, self.read)

    def names(self) -> list[str]:
        return [s.item.name for s in self.panel.pick.items]


@pytest.fixture
def desk(index) -> Desk:
    return Desk(index)


def test_reads_only_when_the_strip_changes(desk):
    assert desk.poll() is NOTHING and desk.reads == 1
    for _ in range(4):
        desk.poll()
    assert desk.reads == 1                         # 商店没变：不认
    desk.shop(3)                                   # 刷新了商店
    desk.poll()
    assert desk.reads == 2
    desk.poll(REFRESH_S)                           # 太久没认：再认一次
    assert desk.reads == 3 and desk.panel.ocr_count == 3
    assert desk.grabs[0] == Rect(412, 1013, 1296, 54)   # 横带从游戏画面 (312, 963) 开始，游戏画面在屏幕 (100, 50)


def test_small_changes_in_the_shop_are_not_worth_reading(desk):
    desk.poll()
    desk.now += SETTLE_S
    for shade in (120, 200, 60, 220):              # 商店里一张卡闪来闪去，鼠标在上面
        desk.image.paste((shade, shade, 40), (860, 930, 1060, 1070))
        desk.poll()
    assert desk.reads == 1
    desk.shop(3)                                   # 刷新了商店：整条都变了
    desk.poll()
    desk.image.paste((250, 250, 250), (860, 930, 1060, 1070))
    desk.poll()                                    # 刚有过大变化：面板可能还没滑到位，再认一次
    assert desk.reads == 3
    desk.image.paste((20, 20, 20), (860, 930, 1060, 1070))
    desk.poll(SETTLE_S)
    assert desk.reads == 3


def test_reads_again_while_the_panel_settles(desk):
    desk.poll()
    desk.pick("死亡之刃", "饮血剑", slide=0.03)      # 名字还在横带下面，什么都没读到
    desk.lines = []
    assert desk.poll() is NOTHING and desk.reads == 2
    desk.pick("死亡之刃", "饮血剑")                  # 滑到位了：画面只多了两行字，也要马上认
    desk.poll()
    assert desk.names() == ["死亡之刃", "饮血剑"] and desk.reads == 3


def test_shows_the_pick_until_the_panel_closes(desk):
    desk.poll()
    desk.pick("死亡之刃", "饮血剑", "夜之锋刃")
    pick = desk.poll()
    assert desk.names() == ["死亡之刃", "饮血剑", "夜之锋刃"] and bool(pick) and pick.missing == ()
    # 标签的位置：卡片正中，名字下面、卡片下沿上面
    middle = pick.items[1].room
    assert middle.left + middle.width / 2 == pytest.approx(100 + 960, abs=1)
    assert 50 + 0.928 * H < middle.top and middle.top + middle.height < 50 + 0.978 * H
    assert pick.items[2].room.left - middle.left == pytest.approx(SPACING * H, abs=1)
    for _ in range(5):
        assert desk.poll(0.35) is pick             # 面板不动：一直是同一份，不重新认
    assert desk.reads == 2
    desk.lines = []                                # 到时间再认一次，偏偏没认出来；画面没变，说明面板还开着
    assert desk.poll(REFRESH_S) is pick and desk.reads == 3
    desk.shop(2)                                   # 选完了：马上收起来
    assert desk.poll(0.35) is NOTHING


def test_keeps_showing_all_of_them_while_one_is_dragged_out(desk):
    desk.pick("死亡之刃", "饮血剑", "夜之锋刃", "蓝霸符", "红霸符")
    pick = desk.poll()
    desk.pick("死亡之刃", "", "夜之锋刃", "蓝霸符", "红霸符")
    desk.image.paste((200, 200, 200), (700, 900, 760, 1060))   # 拖着的那件盖住了一块
    assert desk.poll(0.35) is pick and desk.reads == 2
    desk.pick("巨人杀手", "饮血剑", "夜之锋刃", "蓝霸符", "红霸符")   # 又开了一个锻造器
    desk.image.paste((90, 90, 200), (700, 900, 760, 1060))
    desk.poll(0.35)
    assert desk.names()[0] == "巨人杀手"


def test_the_labels_follow_the_panel_while_it_slides_up(desk):
    desk.pick("死亡之刃", "饮血剑", slide=0.015)     # 还差一点没滑到位就认出来了
    early = desk.poll().items[0].room
    desk.pick("死亡之刃", "饮血剑")
    assert desk.poll().items[0].room.top == pytest.approx(early.top - 0.015 * H, abs=1)
    desk.poll(MIN_GAP_S / 3)
    reads = desk.reads
    desk.shop(1)                                   # 刚认过字：再等等，下次再认
    desk.poll(MIN_GAP_S / 3)
    assert desk.reads == reads and desk.names() == ["死亡之刃", "饮血剑"]


def test_components_have_no_rating_so_nothing_is_shown(desk):
    desk.pick("巨人腰带", "负极斗篷", "女神之泪", "暴风大剑")
    assert desk.poll() is NOTHING and desk.reads == 1
    desk.pick("大亨之铠", "投机者之刃", "")
    pick = desk.poll()
    assert desk.names() == ["大亨之铠", "投机者之刃"] and len(pick.missing) == 1
    assert pick.missing[0].left > pick.items[1].room.left


def test_moving_the_game_window_starts_over(desk):
    desk.pick("死亡之刃", "饮血剑")
    before = desk.poll().items[0].room
    desk.game = Rect(400, 50, 1920, H)
    after = desk.poll().items[0].room
    assert after.left == before.left + 300 and desk.reads == 2
    desk.panel.forget()
    assert desk.panel.pick is NOTHING


def test_found_items_compare_by_value(index):
    a = detect_items(row("死亡之刃", "饮血剑"), index, BAND, H)
    assert a == FoundItems(a.cards, (), a.row) and a != FoundItems(a.cards, (), a.row + 20)


# ---- 和海克斯一起看 ----------------------------------------------------------


class Game:
    """假的游戏窗口：上面是海克斯三选一，底下是选装备，各管各的。"""

    def __init__(self, snap) -> None:
        self.window: GameWindow | None = GameWindow(Rect(0, 0, 1920, H), True)
        self.image = pick_fake.arena()
        self.augments: list[OcrLine] = []
        self.items: list[OcrLine] = []
        self.broken = False
        self.now = 1000.0
        self.closed = 0
        augments, items = AugmentIndex(snap.augments.values(), snap.en_names), ItemIndex(snap.items.values(), snap.en_names)
        self.watcher = AugmentWatcher(lambda: augments, items=lambda: items, find_window=lambda: self.window,
                                      make_grabber=lambda: self, make_engine=lambda: self, clock=lambda: self.now)

    name = "fake"

    def grab(self, rect: Rect) -> Image.Image:
        if self.broken:
            raise OSError("锁屏了")
        return self.image.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

    def close(self) -> None:
        self.closed += 1

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        return list(self.items if image.height < 100 else self.augments)

    def choose(self, *names: str) -> None:
        self.image, self.items = pick_fake.panel(names), row(*names)

    def poll(self, after: float = 0.5) -> AugmentView:
        self.now += after
        return self.watcher.poll()


@pytest.fixture
def game(snap) -> Game:
    return Game(snap)


AUGMENTS = ("Clear Mind", "Cloning", "Beltsmith")


def test_watcher_reports_items_and_augments_side_by_side(game):
    view = game.poll()
    assert view.note == NOTE_LOOKING and not view.pick and view.next_poll == POLL_S
    game.choose("大亨之铠", "投机者之刃", "金币收集者")
    view = game.poll()
    assert [s.item.name for s in view.pick.items] == ["大亨之铠", "投机者之刃", "金币收集者"]
    assert not view.visible and view.note == NOTE_LOOKING and view.next_poll == POLL_SHOWING_S
    # 海克斯三选一这时也出来了（英文客户端）：两边都显示
    game.augments = [OcrLine(n, 670 + (i - 1) * 406 - 60, 123, 120, 26, 0.9) for i, n in enumerate(AUGMENTS)]
    view = game.poll(IDLE_OCR_S)
    assert [c.augment.name for c in view.cards] == ["清晰头脑", "克隆", "带之工匠"] and len(view.pick.items) == 3
    # 装备选完了，海克斯还在
    game.image, game.items = pick_fake.arena(), []
    view = game.poll(POLL_SHOWING_S)
    assert view.visible and not view.pick
    game.augments = []
    game.poll(4)
    assert not game.poll(HOLD_S).visible


def test_watcher_drops_the_pick_when_the_game_is_not_in_front(game):
    game.choose("大亨之铠", "投机者之刃", "金币收集者")
    assert game.poll().pick
    game.window = GameWindow(Rect(0, 0, 1920, H), False)
    view = game.poll()
    assert view.note == NOTE_BACKGROUND and not view.pick
    game.window = GameWindow(Rect(0, 0, 1920, H), True)
    assert game.poll().pick                                 # 切回来马上重新认
    game.broken = True
    view = game.poll(IDLE_OCR_S)
    assert not view.pick and "截图失败" in view.note and game.closed
    game.broken = False
    assert game.poll(IDLE_OCR_S).pick


def test_without_item_names_only_augments_are_watched(snap):
    grabs = []

    class Grabber:
        def grab(self, rect):
            grabs.append(rect)
            return Image.new("RGB", (rect.width, rect.height), (50, 60, 70))

    class Engine:
        def recognize(self, _image):
            return []

    augments = AugmentIndex(snap.augments.values())
    for items in (lambda: None, lambda: ItemIndex([])):
        grabs.clear()
        w = AugmentWatcher(lambda: augments, items=items, find_window=lambda: GameWindow(Rect(0, 0, 1920, H), True),
                           make_grabber=Grabber, make_engine=Engine, clock=lambda: 0.0)
        assert not w.poll().pick and len(grabs) == 2      # 三张卡的名字、整条横带，没有选装备那条


def test_save_capture_also_writes_what_the_item_strip_said(game, tmp_path):
    game.choose("大亨之铠", "投机者之刃", "金币收集者")
    view = game.poll()
    result = save_capture(tmp_path, game.watcher, find_window=lambda: game.window, grabber_factory=lambda: game,
                          diagnose=lambda: Diagnosis(), view=view)
    written = result.png.with_suffix(".txt").read_text(encoding="utf-8")
    assert "这时认出的装备：大亨之铠（相似度 1.0）、投机者之刃" in written
    assert "选装备的横带（相对游戏画面）：左 312 上 963 宽 1296 高 54" in written
    assert "选装备一共识别了 1 次" in written and "'金币收集者'" in written


# ---- 真的文字识别 ------------------------------------------------------------


@pytest.fixture(scope="module")
def engine():
    pytest.importorskip("rapidocr_onnxruntime", exc_type=ImportError)
    from tft_helper.vision.ocr import create_engine

    return create_engine()


def look(image: Image.Image, snap, engine) -> AugmentView:
    class Grabber:
        def grab(self, rect):
            return image.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

    augments, items = AugmentIndex(snap.augments.values(), snap.en_names), ItemIndex(snap.items.values(), snap.en_names)
    return AugmentWatcher(lambda: augments, items=lambda: items, find_window=lambda: GameWindow(Rect(0, 0, *image.size), True),
                          make_grabber=Grabber, make_engine=lambda: engine, clock=lambda: 0.0).poll()


@pytest.mark.parametrize("size", [(1920, 1080), (1280, 720), (2560, 1440), (2560, 1080)])
@pytest.mark.parametrize("english", [True, False], ids=["en", "zh"])
def test_real_ocr_on_drawn_panels(snap, engine, size, english):
    if not english and pick_fake.cjk_font() is None:
        pytest.skip("没有中文字体")
    for ids in (("DA_GuinsoosRageblade", "DA_Morellonomicon", "DA_Deathblade", "DA_WarmogsArmor", "DA_EdgeOfNight"),
                ("DA_HandOfJusticeRadiant", "DA_InfinityEdgeRadiant", "DA_BloodthirsterRadiant"),
                ("DA_Artifact_MogulsMail", "DA_Artifact_GamblersBlade", "DA_Artifact_GoldCollector", HYDRA_ID)):
        names = [snap.en_names[i] if english else snap.items[i].name for i in ids]
        view = look(pick_fake.panel(names, size=size, title="Choose One" if english else "选择一个"), snap, engine)
        assert tuple(s.item.id for s in view.pick.items) == ids and view.pick.missing == ()


HYDRA_ID = "DA_Artifact_TitanicHydra"


@pytest.mark.parametrize("traits", [("Swiftstriker", "Beach Pop", "Hitmaker", "Renegade", "Ionic Spark"),
                                    ("Swiftstriker", "", "Ionic Spark", "Ionic Spark", ""),
                                    ("Ionic Spark",) * 5, ("Ionic Spark", "Encore") * 2])
def test_real_ocr_on_a_shop_finds_nothing(snap, engine, traits):
    shop = pick_fake.write_shop(pick_fake.arena(), traits, ["Jhin", "Mel", "Nasus", "Olaf", "Taric"])
    assert not look(shop, snap, engine).pick
