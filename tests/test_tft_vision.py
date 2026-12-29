"""局内认海克斯：名称匹配、从文字识别结果里找卡、推算没认出的卡、轮询的节奏。

截图和文字识别都换成假的（不需要游戏、不需要 Windows）；最后一个测试用真的 RapidOCR 认一张画出来的
1080p 选择界面（没装 RapidOCR 或者没有中文字体时跳过）。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from tft_helper.data.models import Augment
from tft_helper.vision import augments as aug_mod
from tft_helper.vision.augments import (
    AugmentIndex,
    Slot,
    base_name,
    detect_cards,
    missing_slots,
    normalize_name,
    ocr_scale,
    title_band,
)
from tft_helper.vision.ocr import OcrLine, OcrUnavailable
from tft_helper.vision.screen import CLIENT_LEAGUE, Diagnosis, GameWindow, Rect, WindowInfo
from tft_helper.vision import watcher as watcher_mod
from tft_helper.vision.watcher import (
    HOLD_S,
    IDLE_OCR_S,
    NOTE_BACKGROUND,
    NOTE_BLANK,
    NOTE_LOOKING,
    NOTE_NO_DATA,
    NOTE_NO_WINDOW,
    NOTE_NOT_TFT,
    NOTE_TOO_SMALL,
    RELEASE_S,
    AugmentWatcher,
    save_capture,
)

AUGS = [
    Augment("DA_Lotus2", "珠光莲花 II", "Prismatic", "暴击", "B"),
    Augment("DA_Lotus", "珠光莲花", "Gold", "暴击", "A"),
    Augment("DA_Cheat", "作弊码", "Silver", "刷新", "A"),
    Augment("DA_Money", "恶意货币化", "Gold", "金币", "B"),
    Augment("DA_Tax", "认知税", "Silver", "", "C"),
    Augment("DA_TaxPlus", "认知税+", "Gold", "", "B"),
    Augment("DA_Box1", "盲盒", "Gold", "", ""),
    Augment("DA_Box2", "盲盒", "Gold", "", "S"),
    Augment("DA_Short", "远征", "Silver", "", "B"),
    Augment("DA_Untiered", "生日礼物", "Prismatic", "", ""),
    Augment("DA_ElecI", "电火花", "Silver", "", "A"),
    Augment("DA_ElecII", "电火花 II", "Gold", "", "B"),
]


@pytest.fixture
def index() -> AugmentIndex:
    return AugmentIndex(AUGS)


def line(text: str, cx: float, cy: float, w: float = 120, h: float = 26, score: float = 0.9) -> OcrLine:
    return OcrLine(text, cx - w / 2, cy - h / 2, w, h, score)


# ---- 名称匹配 ----------------------------------------------------------------


def test_names_match_exactly_after_normalizing(index):
    assert normalize_name("珠光莲花 Ⅱ") == normalize_name("珠光莲花 II") == "珠光莲花ii"
    assert index.match("珠光莲花Ⅱ").augment.id == "DA_Lotus2"
    assert index.match("珠光莲花").augment.id == "DA_Lotus"
    assert index.match("作弊码！").augment.id == "DA_Cheat"
    # 英文名里带重音的字母，OCR 认成不带的
    assert normalize_name("Piñata") == normalize_name("Pinata") == "pinata" and normalize_name("强袭者的链枷") == "强袭者的链枷"
    # “+”不能去掉：认知税和认知税+是两张卡
    assert index.match("认知税+").augment.id == "DA_TaxPlus"
    assert index.match("认知税").augment.id == "DA_Tax"


def test_fuzzy_match_and_short_names(index):
    match = index.match("恶意货币花")   # 认错一个字
    assert match.augment.id == "DA_Money" and 0.6 <= match.score < 1
    assert index.match("远征").augment.id == "DA_Short"
    assert index.match("远证") is None          # 两个字只认完全一样的
    assert index.match("你的弈子获得15%攻击速度") is None
    assert index.match("") is None and index.match("！！") is None


def test_same_name_prefers_the_one_on_the_tier_list(index):
    assert index.match("盲盒").augment.id == "DA_Box2"


# ---- 截哪里 ------------------------------------------------------------------


def test_band_follows_the_game_height():
    band = title_band(1920, 1080)
    assert (band.left, band.top, band.width, band.height) == (290, 432, 1340, 259)
    # 带鱼屏：卡片还是在正中，左右范围按画面高度算
    wide = title_band(2560, 1080)
    assert wide.left == 610 and wide.width == 1340
    # 窄的画面截满宽度
    narrow = title_band(1000, 1080)
    assert narrow.left == 0 and narrow.width == 1000
    assert ocr_scale(1080) == 1.0 and ocr_scale(720) == 1.5 and ocr_scale(400) == aug_mod.MAX_UPSCALE


# ---- 找卡 --------------------------------------------------------------------


def scene_lines(names=("珠光莲花 II", "作弊码", "恶意货币化"), row=136, band_width=1340, spacing=406):
    lines = []
    for i, name in enumerate(names):
        cx = band_width / 2 + (i - 1) * spacing
        if name:
            lines.append(line(name, cx, row))
        lines.append(line("你的弈子获得15%攻击速度", cx, row + 48, w=220))
        lines.append(line("每回合开始时获得2金币", cx, row + 74, w=200))
    return lines


def test_detects_three_cards_left_to_right(index):
    cards = detect_cards(scene_lines(), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_Lotus2", "DA_Cheat", "DA_Money"]
    assert missing_slots(cards, 1340, 1080) == []


def test_needs_two_cards_on_the_same_row(index):
    # 只认出一张：可能是棋盘上偶然的文字，不算
    assert detect_cards([line("作弊码", 670, 136)], index, 1080) == []
    # 两张不在同一排
    assert detect_cards([line("作弊码", 264, 136), line("恶意货币化", 1076, 236)], index, 1080) == []
    # 同一张卡上的两行字（离得太近）只算一张
    assert detect_cards([line("作弊码", 670, 136), line("恶意货币化", 700, 140)], index, 1080) == []


def test_a_dropped_level_suffix_is_fixed_by_the_other_cards_rarity(index):
    assert base_name("电火花 II") == base_name("电火花") == "电火花" and base_name("认知税+") == "认知税"
    assert base_name("珠光莲花 Ⅱ") == "珠光莲花" and base_name("Kami") == "kami"
    # 新客户端录像里“电火花 II”被读成“电火花”：另外两张是金色的，三选一品质一样，所以是金色的“电火花 II”
    cards = detect_cards(scene_lines(("电火花", "珠光莲花", "恶意货币化")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_ElecII", "DA_Lotus", "DA_Money"]
    assert cards[0].match.text == "电火花"
    cards = detect_cards(scene_lines(("认知税", "珠光莲花", "恶意货币化")), index, 1080)   # 漏了“+”
    assert cards[0].match.augment.id == "DA_TaxPlus"
    # 品质本来就一样、或者凑不出多数（只认出两张、三张各不一样）时不动
    cards = detect_cards(scene_lines(("电火花", "作弊码", "认知税")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_ElecI", "DA_Cheat", "DA_Tax"]
    cards = detect_cards(scene_lines(("电火花", "", "恶意货币化")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_ElecI", "DA_Money"]
    cards = detect_cards(scene_lines(("珠光莲花 II", "作弊码", "恶意货币化")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_Lotus2", "DA_Cheat", "DA_Money"]


def test_cards_with_the_same_name_are_told_apart_by_rarity():
    # 金色和彩色的“成吨的属性”只差一个感叹号，强度档不一样：看另外两张是什么品质
    index = AugmentIndex([*AUGS, Augment("DA_StatsI", "成吨的属性", "Gold", "", "B"), Augment("DA_StatsII", "成吨的属性！", "Prismatic", "", "A"),
                          Augment("DA_Clone", "克隆", "Prismatic", "", "B")])
    cards = detect_cards(scene_lines(("成吨的属性！", "珠光莲花 II", "克隆")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_StatsII", "DA_Lotus2", "DA_Clone"]
    cards = detect_cards(scene_lines(("成吨的属性！", "珠光莲花", "恶意货币化")), index, 1080)
    assert cards[0].match.augment.id == "DA_StatsI"


def test_infers_where_the_missing_card_is(index):
    cards = detect_cards(scene_lines(("珠光莲花 II", "", "恶意货币化")), index, 1080)
    assert [c.match.augment.id for c in cards] == ["DA_Lotus2", "DA_Money"]
    slots = missing_slots(cards, 1340, 1080)
    assert len(slots) == 1 and abs(slots[0].cx - 670) < 1 and abs(slots[0].spacing - 406) < 1
    cards = detect_cards(scene_lines(("", "作弊码", "恶意货币化")), index, 1080)
    assert [round(s.cx) for s in missing_slots(cards, 1340, 1080)] == [264]
    # 两张卡的位置怎么排都对不上：不瞎猜
    odd = detect_cards([line("作弊码", 300, 136), line("恶意货币化", 560, 136)], index, 1080)
    assert len(odd) == 2 and missing_slots(odd, 1340, 1080) == []


# ---- 轮询 --------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeGrabber:
    def __init__(self, scene) -> None:
        self.scene = scene
        self.grabs: list[Rect] = []
        self.closed = False

    def grab(self, rect: Rect) -> Image.Image:
        self.grabs.append(rect)
        return self.scene.image(rect)

    def close(self) -> None:
        self.closed = True


class FakeEngine:
    name = "fake"

    def __init__(self, scene) -> None:
        self.scene = scene
        self.calls = 0

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        self.calls += 1
        return list(self.scene.lines)


class Scene:
    """假的游戏画面：横带里画几块亮色（标题），文字识别结果直接给。"""

    def __init__(self) -> None:
        self.window: GameWindow | None = GameWindow(Rect(100, 50, 1920, 1080), True)
        self.lines: list[OcrLine] = []
        self.black = False                 # 截到全黑（游戏全屏时）
        self.titles: dict[int, int] = {}   # 标题中心横坐标（横带里）→ 颜色
        self.mode: str | None = "TFT"
        self.mode_calls = 0
        self.engine_error = ""
        self.grabbers: list[FakeGrabber] = []
        self.engines: list[FakeEngine] = []

    def show(self, names, *, colors=None) -> None:
        self.lines = scene_lines(names)
        self.titles = {round(670 + (i - 1) * 406): (colors or [200, 120, 60])[i] for i, n in enumerate(names) if n}

    def hide(self) -> None:
        self.lines = []
        self.titles = {}

    def image(self, rect: Rect) -> Image.Image:
        if self.black:
            return Image.new("RGB", (rect.width, rect.height), (0, 0, 0))
        img = Image.new("RGB", (rect.width, rect.height), (20, 20, 30))
        draw = ImageDraw.Draw(img)
        for cx, color in self.titles.items():
            draw.rectangle((cx - 60, 123, cx + 60, 149), fill=(color, color, color))
        return img

    def bands(self) -> int:
        """整条横带截了几次。"""
        return sum(r.height > 200 for r in self.grabbers[0].grabs)

    def watcher(self, augments=AUGS, clock=None) -> AugmentWatcher:
        index = AugmentIndex(augments) if augments is not None else None

        def make_grabber():
            g = FakeGrabber(self)
            self.grabbers.append(g)
            return g

        def make_engine():
            if self.engine_error:
                raise OcrUnavailable(self.engine_error)
            e = FakeEngine(self)
            self.engines.append(e)
            return e

        def game_mode():
            self.mode_calls += 1
            return self.mode

        return AugmentWatcher(lambda: index, find_window=lambda: self.window, make_grabber=make_grabber,
                              make_engine=make_engine, game_mode=game_mode, clock=clock or Clock())


def test_watcher_finds_cards_and_reports_screen_positions():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    view = w.poll()
    assert view.visible and [c.augment.tier for c in view.cards] == ["B", "A", "B"]
    # 横带从游戏画面 (290, 432) 开始，游戏画面在屏幕 (100, 50)
    first = view.cards[0].title
    assert (first.left, first.top) == (100 + 290 + 264 - 60, 50 + 432 + 136 - 13)
    # 先看三张卡写名字的那一小条，这里名字不在平常的位置，再看整条横带
    assert scene.grabbers[0].grabs == [Rect(498, 558, 1124, 75), Rect(390, 482, 1340, 259)]
    assert w.ocr_count == 1 and w.last_lines


def test_watcher_only_reads_again_when_titles_change():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    first = w.poll()
    clock.now += 0.4
    assert w.poll() is first and w.ocr_count == 1        # 画面没变：不重新识别
    clock.now += 0.4
    scene.show(("珠光莲花 II", "认知税", "恶意货币化"), colors=[200, 90, 60])   # 刷新了中间那张
    view = w.poll()
    assert w.ocr_count == 2 and view.cards[1].augment.id == "DA_Tax"
    clock.now += 3.5                                     # 太久没识别：强制再认一次
    w.poll()
    assert w.ocr_count == 3


def test_watcher_holds_briefly_then_hides_after_the_pick():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    shown = w.poll()
    clock.now += 0.35
    scene.hide()                                         # 选完了
    assert w.poll() is shown                             # 刚认不出：先接着显示一会儿
    clock.now += HOLD_S
    view = w.poll()
    assert not view.visible and view.note == NOTE_LOOKING
    # 没有卡片时，最多每 IDLE_OCR_S 秒识别一次
    count = w.ocr_count
    clock.now += 0.5
    w.poll()
    assert w.ocr_count == count
    clock.now += IDLE_OCR_S
    w.poll()
    assert w.ocr_count == count + 1


def test_watcher_marks_the_card_it_could_not_read():
    scene = Scene()
    w = scene.watcher()
    scene.show(("珠光莲花 II", "", "恶意货币化"))
    view = w.poll()
    assert len(view.cards) == 2 and len(view.missing) == 1
    missing = view.missing[0]
    assert abs((missing.left + missing.width / 2) - (100 + 290 + 670)) <= 1


def test_watcher_pauses_without_game_or_focus_or_outside_tft():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.window = None
    assert w.poll().note == NOTE_NO_WINDOW
    scene.window = GameWindow(Rect(0, 0, 1920, 1080), False)
    assert w.poll().note == NOTE_BACKGROUND
    # 云顶之弈自己的客户端：不用问是什么模式
    scene.window = GameWindow(Rect(0, 0, 1920, 1080), True)
    scene.mode = "ARAM"
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    assert w.poll().visible and scene.mode_calls == 0
    # 以前英雄联盟的游戏窗口：大乱斗也是这个窗口，要问一下模式
    w = scene.watcher(clock=clock)
    scene.window = GameWindow(Rect(0, 0, 1920, 1080), True, client=CLIENT_LEAGUE)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    assert w.poll().note == NOTE_NOT_TFT and w.ocr_count == 0
    # 模式不会每次都问（每 20 秒问一次）
    clock.now += 1
    w.poll()
    assert scene.mode_calls == 1
    # 问不到模式（接口没开）时照常识别
    scene.mode = None
    clock.now += 30
    assert w.poll().visible


def test_watcher_releases_the_engine_after_leaving_the_game():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    assert w.poll().visible
    scene.window = None
    w.poll()
    clock.now += RELEASE_S + 1
    w.poll()
    assert scene.grabbers[0].closed
    assert w._engine is None


def test_watcher_reports_missing_data_or_ocr():
    scene = Scene()
    w = scene.watcher(augments=None)
    assert w.poll().note == NOTE_NO_DATA
    scene = Scene()
    scene.engine_error = "没有安装文字识别（rapidocr_onnxruntime）"
    w = scene.watcher()
    assert w.poll().note == "文字识别不可用：没有安装文字识别（rapidocr_onnxruntime）"


def test_watcher_says_so_when_the_game_window_is_too_small():
    scene = Scene()
    w = scene.watcher()
    scene.window = GameWindow(Rect(0, 0, 463, 264), True)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    view = w.poll()
    assert view.note == NOTE_TOO_SMALL.format(height=264) and w.ocr_count == 0 and not scene.grabbers


def test_watcher_says_so_when_the_screen_is_black():
    scene = Scene()
    clock = Clock()
    w = scene.watcher(clock=clock)
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    scene.black = True                     # 游戏用全屏：截到的是全黑
    view = w.poll()
    assert view.note == NOTE_BLANK and not view.visible and w.ocr_count == 0
    clock.now += 0.5
    assert w.poll().note == NOTE_BLANK and scene.bands() == 1   # 整条横带隔一会儿才再截
    scene.black = False                    # 改成窗口化以后照常识别
    clock.now += IDLE_OCR_S
    assert w.poll().visible


TFT_WINDOW = WindowInfo(42, 7, "TFTClient-Win64-Shipping.exe", "Teamfight Tactics", "UnrealWindow",
                        Rect(100, 50, 1920, 1080), True, False)
CHAT = WindowInfo(43, 8, "chat.exe", "私聊：某某", "ChatWindow", Rect(0, 0, 800, 600), True, False)


def test_save_capture_writes_the_screen_and_what_was_read(tmp_path):
    scene = Scene()
    scene.window = GameWindow(Rect(100, 50, 1920, 1080), True, title="Teamfight Tactics", class_name="UnrealWindow",
                              exe="TFTClient-Win64-Shipping.exe")
    w = scene.watcher()
    scene.show(("珠光莲花 II", "作弊码", "恶意货币化"))
    view = w.poll()
    diag = Diagnosis((TFT_WINDOW,), CHAT, Rect(0, 0, 2560, 1440))
    result = save_capture(tmp_path / "captures", w, find_window=lambda: scene.window,
                          grabber_factory=lambda: FakeGrabber(scene), diagnose=lambda: diag, view=view)
    assert result.found and not result.blank and result.summary == "截到了游戏画面。"
    assert result.png.suffix == ".png" and Image.open(result.png).size == (1920, 1080)
    text = result.png.with_suffix(".txt").read_text(encoding="utf-8")
    assert "1920×1080" in text and "珠光莲花 II（B档" in text and "'作弊码'" in text
    assert "云顶之弈客户端" in text and "TFTClient-Win64-Shipping.exe" in text and "截图全黑：否" in text
    assert "和游戏有关的窗口（1 个）" in text
    # 和游戏无关的前台窗口不写标题
    assert "chat.exe" in text and "私聊" not in text


def test_save_capture_without_the_game_saves_the_whole_screen(tmp_path):
    scene = Scene()
    w = scene.watcher()
    grabber = FakeGrabber(scene)
    result = save_capture(tmp_path, w, find_window=lambda: None, grabber_factory=lambda: grabber,
                          diagnose=lambda: Diagnosis((), None, Rect(0, 0, 2560, 1440)))
    assert not result.found and grabber.grabs == [Rect(0, 0, 2560, 1440)] and grabber.closed
    assert "没找到云顶之弈的游戏窗口" in result.summary
    text = result.png.with_suffix(".txt").read_text(encoding="utf-8")
    assert "游戏窗口：没找到" in text and "2560×1440" in text and "和游戏有关的窗口（0 个）" in text
    # 全屏时截到全黑：提示改成窗口化
    scene.black = True
    result = save_capture(tmp_path, w, find_window=lambda: scene.window, grabber_factory=lambda: FakeGrabber(scene),
                          diagnose=lambda: Diagnosis(error="不是 Windows"))
    assert result.found and result.blank and "窗口化" in result.summary
    assert "窗口信息拿不到：不是 Windows" in result.png.with_suffix(".txt").read_text(encoding="utf-8")
    with pytest.raises(RuntimeError):
        save_capture(tmp_path, w, find_window=lambda: None, diagnose=lambda: Diagnosis())


def test_slot_is_a_plain_value():
    assert Slot(1.0, 2.0) == Slot(1.0, 2.0)


# ---- 真的文字识别 ------------------------------------------------------------

FONTS = ["/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
         os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyh.ttc")]


def test_real_ocr_on_a_drawn_1080p_pick_screen():
    # 装了但加载不了（比如 Linux 上缺 OpenCV 要的系统库）也跳过
    pytest.importorskip("rapidocr_onnxruntime", exc_type=ImportError)
    font_path = next((f for f in FONTS if Path(f).exists()), None)
    if font_path is None:
        pytest.skip("没有中文字体")
    from PIL import ImageFont

    from tft_helper.vision.ocr import create_engine

    screen = Image.new("RGB", (1920, 1080), (30, 40, 55))
    draw = ImageDraw.Draw(screen)
    title = ImageFont.truetype(font_path, 24)
    body = ImageFont.truetype(font_path, 17)
    for i, name in enumerate(("珠光莲花 II", "作弊码", "恶意货币化")):
        cx = 960 + (i - 1) * 406
        draw.rounded_rectangle((cx - 150, 300, cx + 150, 830), 12, fill=(20, 26, 38), outline=(200, 170, 90))
        draw.text((cx, 567), name, font=title, fill=(245, 235, 210), anchor="mm")
        draw.text((cx, 615), "你的弈子获得 15% 攻击速度", font=body, fill=(200, 200, 200), anchor="mm")

    class ScreenGrabber:
        def grab(self, rect):
            return screen.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

        def close(self):
            pass

    index = AugmentIndex(AUGS)
    w = AugmentWatcher(lambda: index, find_window=lambda: GameWindow(Rect(0, 0, 1920, 1080), True),
                       make_grabber=ScreenGrabber, make_engine=create_engine, game_mode=lambda: None, clock=Clock())
    view = w.poll()
    w.close()
    assert [c.augment.id for c in view.cards] == ["DA_Lotus2", "DA_Cheat", "DA_Money"]
    # 标题在屏幕上的位置和画的一样（误差几个像素）
    assert abs(view.cards[1].title.left + view.cards[1].title.width / 2 - 960) < 8
    assert abs(view.cards[1].title.top + view.cards[1].title.height / 2 - 567) < 8


def test_watcher_module_has_no_qt():
    # 识别逻辑不依赖 Qt（后台线程里跑，也方便测试）
    source = Path(watcher_mod.__file__).read_text(encoding="utf-8")
    assert "PySide6" not in source
