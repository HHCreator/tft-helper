"""拿录像当游戏画面，跑一遍小窗的局内识别（vod/live.py）。画面是画出来的（pick_fake.py、shop_fake.py），文字识别大多换成假的。"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Generator, Sequence

import numpy as np
import pytest
from PIL import Image

import pick_fake
import shop_fake
from live_fake import Pictures, bilingual, painter
from shop_fake import Card
from tft_fake import details, planner, raw_data, snap  # noqa: F401  （snap 这些是 fixture）
from tft_helper.dev.journal import Journal
from tft_helper.vision.augments import title_band
from tft_helper.vision.items import NAME_Y, SPACING, item_band
from tft_helper.vision.ocr import OcrLine, OcrUnavailable, create_engine
from tft_helper.vod import live
from tft_helper.vod.board import TraitTable
from tft_helper.vod.hud import Frame
from vod_fake import FakeVideo, Script, units

H = 1080
ARTIFACTS = ("大亨之铠", "投机者之刃", "金币收集者")
AUGMENTS = ("清晰头脑", "克隆", "带之工匠")


def item_lines(names: Sequence[str]) -> list[OcrLine]:
    band = item_band(1920, H)
    return [OcrLine(n, band.width / 2 + (i - (len(names) - 1) / 2) * SPACING * H - 7 * len(n), NAME_Y * H - band.top - 9,
                    14 * len(n), 18, 0.9) for i, n in enumerate(names) if n]


def augment_lines(names: Sequence[str]) -> list[OcrLine]:
    return [OcrLine(n, 670 + (i - 1) * 406 - 60, 123, 120, 26, 0.9) for i, n in enumerate(names)]


def with_augments(image: Image.Image) -> Image.Image:
    """在三张海克斯卡写标题的地方涂上颜色：标题没变时小窗不会再认字。"""
    image, band = image.copy(), title_band(1920, H)
    for line in augment_lines(AUGMENTS):
        image.paste((230, 220, 190), (round(band.left + line.x), band.top + 123, round(band.left + line.x + 120), band.top + 149))
    return image


class Clip:
    """一段假录像，一步是 (停留几秒, 画面, 选装备那条写着什么, 海克斯那条写着什么)。用起来和 video.Video 一样，也当文字识别。"""

    name = "fake"
    start = 0.0

    def __init__(self, *steps: tuple[float, Image.Image, Sequence[str], Sequence[str]]) -> None:
        self.steps = steps
        self.step = steps[0]

    def frames(self) -> Generator[Frame, float, None]:
        t, end = 0.0, 0.0
        for step in self.steps:
            self.step, end = step, end + step[0]
            image = np.asarray(step[1])
            while t < end - 1e-6:
                t += (yield Frame(image, round(t, 3))) or 0.2

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        _, _, items, augments = self.step
        return item_lines(items) if image.height < 100 else augment_lines(augments)


@pytest.fixture
def instant(monkeypatch):
    """认字、比画面都当作不花时间：结果不随机器快慢变。"""
    monkeypatch.setattr(live, "time", SimpleNamespace(perf_counter=lambda: 0.0))


def test_replay_lists_what_the_overlay_would_have_shown(snap, instant):
    shop, other = pick_fake.arena(), pick_fake.arena()
    other.paste((200, 40, 40), (400, 940, 900, 1060))        # 刷新了商店
    slide = [with_augments(pick_fake.panel(ARTIFACTS, slide=0.2 - 0.05 * i)) for i in range(4)]
    clip = Clip((2, shop, (), ()), (2, with_augments(other), (), AUGMENTS),
                *((0.1, image, (), AUGMENTS) for image in slide),
                (3, with_augments(pick_fake.panel(ARTIFACTS)), ARTIFACTS, AUGMENTS),
                (3, shop, (), ()))
    out = live.Result()
    shown = list(live.replay(clip, snap, engine=lambda: clip, out=out))
    assert shown == out.shown and [s.kind for s in shown] == ["装备", "海克斯"]
    items, augments = shown
    assert items.names == ARTIFACTS and items.missing == 0 and items.scores == (1, 1, 1)
    assert 4.4 <= items.start < 5 and 7.4 <= items.end < 7.9       # 4.4 秒时滑到位，7.4 秒时收起来
    assert items.settled is not None and 0 <= items.settled < 0.6
    assert augments.names == AUGMENTS and 2 <= augments.start < 4.5 and 7.4 <= augments.end < 9
    assert out.item_reads <= 8 and len(out.reads) > out.item_reads and out.seconds == pytest.approx(10.3, abs=0.15)
    assert min(out.opened) > live.STRIP_CHANGE

    line = live.line_of(items)
    assert line.startswith("0:04.") and "装备 3：大亨之铠、投机者之刃、金币收集者" in line and "秒后认出" in line
    text = "\n".join(live.summary(out))
    assert "装备：显示 1 次，3 张（3 张名字完全一致），0 张没认出" in text and "海克斯：显示 1 次" in text


def test_replay_reports_unread_and_misread_cards(snap, instant):
    clip = Clip((2, pick_fake.panel(ARTIFACTS), ("大亨之铠", "投机者之刀", "看不清"), ()))
    (shown,) = live.replay(clip, snap, engine=lambda: clip)
    assert shown.names == ("大亨之铠", "投机者之刃") and shown.missing == 1
    line = live.line_of(shown)
    assert "1 张没认出" in line and "不完全一致：投机者之刃（0." in line
    assert "没有" in "\n".join(live.summary(live.Result()))    # 什么都没看到时也能汇总


def test_replay_can_pretend_the_game_window_is_smaller(snap, instant):
    sizes = []

    class Small(Clip):
        def recognize(self, image):
            sizes.append(image.size)
            return []

    clip = Small((1, pick_fake.panel(ARTIFACTS), ARTIFACTS, ()))
    assert list(live.replay(clip, snap, height=720, engine=lambda: clip)) == []
    assert sizes and all(w < 1920 and h < 400 for w, h in sizes)


# ---- 购买框标记 --------------------------------------------------------------


class ShopClip:
    """一段购买框的假录像，一步是 (停留几秒, 五张牌)。"""

    start = 0.0

    def __init__(self, *steps: tuple[float, Sequence[Card | None]]) -> None:
        self.steps = steps
        self.paint = shop_fake.ShopPainter(shop_fake.collab_snapshot())

    def frames(self) -> Generator[Frame, float, None]:
        t, end = 0.0, 0.0
        for seconds, cards in self.steps:
            since, end = t, end + seconds
            while t < end - 1e-6:
                t += (yield Frame(np.asarray(self.paint(cards, t=t - since)), round(t, 3))) or 0.2


def test_replay_of_the_shop_marks(monkeypatch, capsys):
    pytest.importorskip("rapidocr_onnxruntime", exc_type=ImportError)
    kayn, draven, annie, jhin, vi, yone, galio, sett, lux, senna = (
        Card(f"DA_{n}19") for n in ("Kayn", "Draven", "Annie", "Jhin", "Vi", "Yone", "Galio", "Sett", "Lux", "Senna"))
    first = (kayn, draven, annie, jhin, vi)
    second = (shop_fake.replace(yone, collab=True, owned=True), galio, shop_fake.replace(sett, collab=True), lux, senna)
    again = (shop_fake.replace(yone, collab=True, planned=True), *first[1:])       # 买走的永恩又出现了，在阵容规划器里
    clip = ShopClip((3, first), (3, second), (1, (None, *second[1:])), (2, first), (2, again))
    monkeypatch.setattr(live, "Video", lambda path, start, end: clip)
    monkeypatch.setattr(live, "load_raw", lambda _client, _lang, en_names=False: shop_fake.collab_raw())
    assert live.main(["一局.mp4", "--shop"]) == 0
    said = capsys.readouterr().out.splitlines()
    assert len(said) == 16 + 4
    assert sum(line.endswith("没标") for line in said) == 13
    yones = [line for line in said if "永恩  " in line]
    assert re.match(r"0:03\.[0-4]–0:06\.[0-4]  第 1 格 永恩  合奏（0\.\d 秒后标上）、已有（0\.\d 秒后标上）$", yones[0])
    assert re.match(r"0:09\.[0-4]–0:1[01]\.\d  第 1 格 永恩  合奏（0\.\d 秒后标上）、买过（0\.\d 秒后标上）$", yones[1]) and len(yones) == 2
    counts = "摆出来 16 张牌：标了已有的 1 张、买过的 1 张（0 张中间去掉过），标了合奏的 3 张；看出来买走 1 张"
    assert counts in said and said[-1].endswith("这一局的合奏：永恩、瑟提")
    assert live.main(["一局.mp4", "--shop", "--summary", "--height", "720"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == counts


def test_shop_summary_without_any_shop():
    text = "\n".join(live.shop_summary(shop_fake.collab_snapshot(), live.ShopResult(), []))
    assert "摆出来 0 张牌" in text and "没有" in text


# ---- 命令行：真的录像文件、真的文字识别 --------------------------------------


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(live, "load_raw", lambda _client, _lang, en_names=False: raw_data())


def test_command_line(offline, snap, tmp_path, capsys):
    cv2 = pytest.importorskip("cv2")
    pytest.importorskip("rapidocr_onnxruntime", exc_type=ImportError)
    names = [snap.en_names[i.id] for i in snap.items.values() if i.name in ARTIFACTS]
    path = tmp_path / "一局.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (1920, 1080))
    if not writer.isOpened():
        pytest.skip("这台机器的 OpenCV 不能写视频")
    for image, count in ((pick_fake.arena(), 10), (pick_fake.panel(names), 20), (pick_fake.arena(), 10)):
        frame = np.ascontiguousarray(np.asarray(image)[..., ::-1])
        for _ in range(count):
            writer.write(frame)
    writer.release()

    assert live.main([str(path)]) == 0
    said = capsys.readouterr().out
    assert "装备 3：" in said and all(n in said for n in ARTIFACTS) and "装备：显示 1 次" in said
    assert live.main([str(path), "--summary", "--start", "0:00", "--end", "0:00.5"]) == 0
    said = capsys.readouterr().out
    assert "装备 3：" not in said and "装备：显示 0 次" in said


def test_command_line_says_what_is_wrong(offline, tmp_path, capsys):
    pytest.importorskip("cv2")
    assert live.main([str(tmp_path / "没有.mp4")]) == 1
    assert "找不到文件" in capsys.readouterr().err


# ---- “实时”页 ----------------------------------------------------------------


def test_the_live_page_can_be_run_on_a_recording(planner, details, tmp_path):  # noqa: F811
    """真的认字、真的排路，画面是画出来的：首选换了打一行，最后写花了多少、等了多久。"""
    planner = bilingual(planner, details)
    g = Script(painter(planner).snap, TraitTable.from_snapshot(planner.snap), stage="2-1", level=4, gold=10, health=(100, 1), shop=units("Sett Nasus Varus Kennen Elise"))
    g.board("Olaf Taric", 6).buy(1).board("Olaf Taric Nasus", 8)
    try:
        create_engine()
    except OcrUnavailable as exc:
        pytest.skip(str(exc))
    out = live.AdviceResult()
    ((t, view),) = live.replay_advice(FakeVideo(g.steps, painter(planner)), planner, files=Pictures(), journal=Journal(tmp_path), out=out)
    assert view.now.stage == "2-1" and 1 < t < 15 and live.advice_line(t, view).split("  ")[1] == "2-1"
    assert out.looks == len(out.waits) or out.looks > len(out.waits) > 0
    text = "\n".join(live.advice_summary(out))
    assert "占一个核的" in text and "正在看" in text and len(list(tmp_path.glob("对局 *.readings.jsonl"))) == 1
