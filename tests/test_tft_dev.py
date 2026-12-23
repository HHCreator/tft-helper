"""开发者功能：认出装备栏里的装备（模板匹配），自动填进“装备”页。只有从源码运行、打开开发者模式时才有。

图标用随机花纹代替 MetaTFT 的装备图标（每种装备一种花纹），截图是假的游戏画面。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

pytest.importorskip("cv2", reason="没装 OpenCV，或者加载不了", exc_type=ImportError)
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from tft_fake import fake, snap  # noqa: E402,F401  （fixture）
from tft_helper.dev.features import DevFeatures  # noqa: E402
from tft_helper.dev.items import ItemMatcher, count, region  # noqa: E402
from tft_helper.ui import app as tft_app  # noqa: E402
from tft_helper.ui.icons import item_key  # noqa: E402
from tft_helper.ui.overlay import Overlay  # noqa: E402
from tft_helper.ui.store import DataStore  # noqa: E402
from tft_helper.vision.screen import GameWindow, Rect  # noqa: E402


def pattern(seed: int, size: int = 64) -> np.ndarray:
    """一种装备的“图标”：8×8 的随机色块放大，和真图标一样有大块的颜色。"""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
    return np.asarray(Image.fromarray(small).resize((size, size), Image.NEAREST))


def scene(items: list[str], ids: list[str], *, width=1920, height=1080, size=34) -> Image.Image:
    """假的游戏画面：杂乱的背景，装备栏的位置放几个带框的图标。"""
    rng = np.random.default_rng(99)
    image = Image.fromarray(rng.integers(30, 90, (height, width, 3), dtype=np.uint8))
    left, top, _, _ = region(width, height)
    for k, item in enumerate(items):
        x, y = left + 50 + (k % 2) * (size + 24), top + 30 + k * (size + 16)
        image.paste(Image.new("RGB", (size + 6, size + 6), (190, 160, 90)), (x - 3, y - 3))
        icon = Image.fromarray(pattern(ids.index(item))).resize((size, size), Image.BICUBIC)
        image.paste(icon, (x, y))
    return image


def test_region_is_left_of_the_board():
    left, top, right, bottom = region(1920, 1080)
    assert (left, top, right, bottom) == (42, 432, 636, 950)
    wide = region(2560, 1080)
    assert wide[0] == 42 + 320 and wide[2] - wide[0] == right - left


def test_matcher_finds_and_counts_items():
    ids = [f"comp{i}" for i in range(6)] + ["built0", "built1"]
    icons = {item: pattern(i) for i, item in enumerate(ids)}
    matcher = ItemMatcher(icons, ids[:6])
    placed = ["comp0", "comp3", "comp3", "built1"]
    image = scene(placed, ids)
    left, top, right, bottom = region(1920, 1080)
    found = matcher.find(np.asarray(image.crop((left, top, right, bottom))), 1080)
    assert count(found) == {"comp0": 1, "comp3": 2, "built1": 1}
    # 第二次直接用上次的图标大小
    assert matcher.size is not None
    assert count(matcher.find(np.asarray(image.crop((left, top, right, bottom))), 1080)) == count(found)
    # 什么都没有的画面：一个都不认
    empty = scene([], ids)
    assert matcher.find(np.asarray(empty.crop((left, top, right, bottom))), 1080) == []


def test_matcher_on_a_1440p_screen():
    ids = [f"comp{i}" for i in range(6)]
    matcher = ItemMatcher({item: pattern(i) for i, item in enumerate(ids)}, ids)
    image = scene(["comp1", "comp2"], ids, width=2560, height=1440, size=45)
    left, top, right, bottom = region(2560, 1440)
    found = matcher.find(np.asarray(image.crop((left, top, right, bottom))), 1440)
    assert count(found) == {"comp1": 1, "comp2": 1}


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_dev_features_fill_the_items_page(qapp, snap, tmp_path):
    store = DataStore()
    window = Overlay(store, on_quit=lambda: None)
    store.loaded.emit(snap)
    components = [i.id for i in snap.components()]
    built = list(window.items_page.built_buttons)[:3]
    ids = components + built
    icon_dir = tmp_path / "icons"
    for i, item in enumerate(ids):
        path = icon_dir / f"{item_key(item).lower()}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(pattern(i)).save(path)
    placed = [components[0], components[0], components[4], built[1]]
    screen = scene(placed, ids)

    class Grabber:
        def grab(self, rect: Rect) -> Image.Image:
            return screen.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

        def close(self) -> None:
            pass

    dev = DevFeatures(window, icon_dir=icon_dir, find_window=lambda: GameWindow(Rect(0, 0, 1920, 1080), True),
                      make_grabber=Grabber, interval=0.05)
    dev.set_enabled(True)
    page = window.items_page
    deadline = time.time() + 10
    while page.have() != {components[0]: 2, components[4]: 1} and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert page.have() == {components[0]: 2, components[4]: 1}
    assert page.built() == {built[1]: 1}
    assert "装备栏里认出 4 件" in page.dev_status.text()
    dev.set_enabled(False)
    assert page.dev_status.isHidden()
    window.close()


def test_dev_features_need_data_first(qapp):
    window = Overlay(DataStore(), on_quit=lambda: None)
    dev = DevFeatures(window, find_window=lambda: None)
    dev.set_enabled(True)
    assert not dev.enabled and "数据还没下载好" in window.items_page.dev_status.text()
    window.close()


def test_dev_mode_only_with_the_flag(monkeypatch):
    monkeypatch.delenv("TFT_HELPER_DEV", raising=False)
    assert tft_app.load_dev([]) is None
    assert tft_app.load_dev(["--dev"]) is DevFeatures
    monkeypatch.setenv("TFT_HELPER_DEV", "1")
    assert tft_app.load_dev([]) is DevFeatures
