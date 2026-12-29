"""三选一的快认法（vision/titles.py，watcher.py 里快的那条）：一出现就认、换卡就跟上、被小窗盖住时让开。

画面是画出来的，字用画的亮条代替，文字识别是假的：每张卡的名字按颜色认。"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tft_helper.vision import titles as T
from tft_helper.vision.ocr import OcrLine
from tft_helper.vision.screen import GameWindow, Rect, in_front, overlaps
from tft_helper.vision.watcher import IDLE_OCR_S, MISSES, NOTE_BLOCKED, POLL_SHOWING_S, AugmentWatcher
from test_tft_vision import AUGS, AugmentIndex, Clock

GAME = Rect(100, 50, 1920, 1080)
NAMES = ("珠光莲花 II", "作弊码", "恶意货币化")
IDS = ["DA_Lotus2", "DA_Cheat", "DA_Money"]
BOARD, CARD = (120, 70, 170), (10, 8, 24)


class Table:
    """假的游戏：三张卡，每张的名字是一条亮的，亮度是名字的编号。"""

    def __init__(self, game: Rect = GAME) -> None:
        self.game = game
        self.cards: list[str] | None = None      # 三张卡的名字，没在选时是 None；空字符串是正在翻的卡
        self.words: list[str] = []
        self.clock = Clock()
        self.cover: Rect | None = None
        self.quick = self.full = 0
        self.full_lines: list[OcrLine] = []
        index = AugmentIndex(AUGS)
        self.watcher = AugmentWatcher(lambda: index, find_window=lambda: GameWindow(self.game, True), make_grabber=lambda: self,
                                      make_engine=lambda: self, clock=self.clock, cover=lambda: self.cover)

    def picture(self) -> Image.Image:
        g = self.game
        image = Image.new("RGB", (g.width, g.height), BOARD)
        draw = ImageDraw.Draw(image)
        for slot, name in zip(T.SLOTS, self.cards or ()):
            cx = g.width / 2 + slot * T.SPACING * g.height
            draw.rectangle((cx - 0.13 * g.height, 0.28 * g.height, cx + 0.13 * g.height, 0.74 * g.height), fill=CARD)
            if name:
                if name not in self.words:
                    self.words.append(name)
                half, y = len(name) * 0.01 * g.height, T.TITLE_Y * g.height
                shade = 150 + 10 * self.words.index(name)
                draw.rectangle((cx - half, y - 0.009 * g.height, cx + half, y + 0.009 * g.height), fill=(shade,) * 3)
        if self.cover is not None:
            c = self.cover
            draw.rectangle((c.left - g.left, c.top - g.top, c.left - g.left + c.width - 1, c.top - g.top + c.height - 1), fill=(40, 44, 60))
        return image

    def grab(self, rect: Rect) -> Image.Image:
        x, y = rect.left - self.game.left, rect.top - self.game.top
        return self.picture().crop((x, y, x + rect.width, y + rect.height))

    def close(self) -> None:
        pass

    def read_rows(self, crops):
        self.quick += 1
        return [(self.words[round((int(np.median(c[len(c) // 2])) - 150) / 10)], 0.99) for c in crops]

    def recognize(self, _image):
        self.full += 1
        return list(self.full_lines)

    def look(self, wait: float = POLL_SHOWING_S):
        self.clock.now += wait
        return self.watcher.poll()


def names(view) -> list[str]:
    return [c.augment.id for c in view.cards]


@pytest.mark.parametrize("size", [(1920, 1080), (1280, 720), (2560, 1440), (2560, 1080), (1004, 678)])
def test_finds_the_three_names_at_any_size(size):
    table = Table(Rect(0, 0, *size))
    w, h = size
    strip = T.title_strip(w, h)
    board = table.grab(Rect(strip.left, strip.top, strip.width, strip.height))
    assert T.find_spots(board, strip, w, h) == []
    table.cards = list(NAMES)
    spots = T.find_spots(table.grab(Rect(strip.left, strip.top, strip.width, strip.height)), strip, w, h)
    assert [s.slot for s in spots] == [-1, 0, 1]
    for s in spots:
        assert abs((s.x0 + s.x1) / 2 + strip.left - w / 2 - s.slot * T.SPACING * h) < 3
        assert abs((s.y0 + s.y1) / 2 + strip.top - T.TITLE_Y * h) < 3


def test_cards_show_on_the_very_next_look_without_the_slow_read():
    table = Table()
    assert not table.look().visible and table.full == 1          # 平时：整条横带隔好几秒才认一次
    table.cards = list(NAMES)
    view = table.look()
    assert names(view) == IDS and table.quick == 1 and table.full == 1
    middle = view.cards[1].title
    assert abs(middle.left + middle.width / 2 - (GAME.left + 960)) < 3
    assert abs(middle.top + middle.height / 2 - (GAME.top + T.TITLE_Y * 1080)) < 3
    for _ in range(5):                                            # 画面没变：不再认
        assert names(table.look()) == IDS
    assert table.quick == 1 and table.full == 1


def test_a_rerolled_card_never_keeps_the_old_label():
    table = Table()
    table.cards = list(NAMES)
    assert names(table.look()) == IDS
    table.cards = [NAMES[0], "", NAMES[2]]                        # 正在翻：先收掉这一张的标签，也不写“没认出”
    view = table.look()
    assert names(view) == [IDS[0], IDS[2]] and view.missing == ()
    table.cards = [NAMES[0], "生日礼物", NAMES[2]]
    assert names(table.look()) == [IDS[0], "DA_Untiered", IDS[2]]


def test_labels_go_away_soon_after_the_pick_but_not_for_one_bad_look():
    table = Table()
    table.cards = list(NAMES)
    table.look()
    table.cards = None
    for _ in range(MISSES - 1):
        assert names(table.look()) == IDS
    assert not table.look().visible


def test_asks_the_slow_way_once_when_one_name_cannot_be_read():
    table = Table()
    table.cards = [NAMES[0], "乱七八糟", NAMES[2]]
    assert not table.look().visible                               # 只认出两张：等下一眼一样才算
    view = table.look()
    assert names(view) == [IDS[0], IDS[2]] and len(view.missing) == 1
    band_y = (T.TITLE_Y - 0.40) * 1080
    table.full_lines = [OcrLine(n, 670 + s * 430 - 60, band_y - 12, 120, 24) for s, n in zip(T.SLOTS, NAMES)]
    table.look(1.0)
    before = table.full
    view = table.look()
    assert names(view) == IDS and before <= 2
    assert names(table.look()) == IDS


def test_slow_read_is_not_repeated_for_the_same_unreadable_picture():
    table = Table()
    table.cards = ["乱七八糟", "乱八七糟", "七乱八糟"]
    for _ in range(int(IDLE_OCR_S / POLL_SHOWING_S) - 2):
        assert not table.look().visible
    assert table.full <= 2


def test_asks_our_window_to_step_aside_when_it_hides_a_name():
    table = Table()
    table.cards = list(NAMES)
    table.cover = T.title_rect(1, GAME)                           # 小窗盖住最右边那张的名字
    view = table.look()
    assert view.blocked and view.note == NOTE_BLOCKED and view.next_poll == POLL_SHOWING_S
    table.cover = Rect(GAME.left + 300, GAME.top + 300, 900, 500)     # 只露出一张
    table.watcher._forget_all()
    view = table.look()
    assert view.blocked and not view.cards
    table.cover = None                                            # 让开了
    view = table.look()
    assert names(view) == IDS and not view.blocked


def test_our_window_elsewhere_or_no_choice_is_not_blocking():
    table = Table()
    table.cover = Rect(GAME.left + 1476, GAME.top + 80, 420, 680)     # 默认的位置：盖着右边那张卡的边，没盖住名字
    assert not table.look().blocked
    table.cards = list(NAMES)
    view = table.look()
    assert names(view) == IDS and not view.blocked
    table.cards, table.cover = None, T.title_rect(0, GAME)            # 没在选海克斯，盖在棋盘上
    for _ in range(MISSES + 1):
        view = table.look()
    assert not view.blocked and not view.visible


def test_clicking_our_own_window_does_not_count_as_leaving_the_game():
    game, own, other = 10, 20, 30
    assert in_front(False, game, game, own)
    assert in_front(True, own, game, own) and in_front(True, 0, game, own)      # 刚才在玩，点了一下小窗
    assert not in_front(True, other, game, own)
    assert not in_front(False, own, game, own)                                  # 从浏览器点过来的


def test_overlaps():
    a = Rect(0, 0, 10, 10)
    assert overlaps(a, Rect(9, 9, 5, 5)) and not overlaps(a, Rect(10, 0, 5, 5)) and not overlaps(a, Rect(0, 10, 5, 5))
