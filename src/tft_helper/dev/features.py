"""开发者功能的入口：给小窗加三页，“选路”（routes_page.py）、“合奏”（shop_marks.py，还在购买框上画标记）和“实时”
（live_page.py，自己看对局画面，说现在该留意什么、最指着哪三条路），再管认装备。

认装备：认出游戏画面里装备栏的散件和成装，自动填进“装备”页，“装备”页和“选路”页就按这些来。

在 ⋯ 菜单里打开“认装备推荐阵容（开发者）”后，每 INTERVAL_S 秒截一次装备栏那块（游戏在前台时），认出来的个数有变化
才更新“装备”页（会覆盖手动点的个数；关掉后保留最后一次的结果）。认法见 dev/items.py。
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from tft_helper.dev.live_page import LiveFeature
from tft_helper.dev.routes_page import RoutesPage
from tft_helper.dev.shop_marks import ShopFeature
from tft_helper.settings import data_dir
from tft_helper.ui.icons import item_key
from tft_helper.ui.overlay import Overlay
from tft_helper.ui.theme import WARN, dim, span
from tft_helper.vision.screen import GameWindow, Rect, ScreenGrabber, find_game_window, make_grabber

logger = logging.getLogger(__name__)

INTERVAL_S = 3.0


class DevFeatures(QObject):
    _found = Signal(object, object, str)   # 散件 {id: 个数}, 成装 {id: 个数}, 状态

    def __init__(
        self,
        window: Overlay,
        *,
        icon_dir: Path | None = None,
        find_window: Callable[[], GameWindow | None] = find_game_window,
        make_grabber: Callable[[], ScreenGrabber] = make_grabber,
        interval: float = INTERVAL_S,
    ) -> None:
        super().__init__(window)
        self.window = window
        self.icon_dir = icon_dir or (data_dir() / "icons")
        self._find_window = find_window
        self._make_grabber = make_grabber
        self.interval = interval
        self.enabled = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: tuple[dict[str, int], dict[str, int]] | None = None
        self._found.connect(self._on_found)
        self.routes = RoutesPage(window.items_page, window.icons)
        window.add_page("选路", self.routes)
        window.store.loaded.connect(self.routes.set_snapshot)
        self.routes.open_comp.connect(window.open_comp)
        self.routes.edit_items.connect(lambda: window.show_tab(1))
        window.live_changed.connect(lambda view: self.routes.picker.set_seen([c.augment.id for c in view.cards]))
        self.shop = ShopFeature(window)
        self.live = LiveFeature(window, self.routes, self.shop)

    def close(self) -> None:
        """退出前停下后台线程，收起购买框上的标记。"""
        self.set_enabled(False)
        self.shop.close()
        self.live.close()

    def set_enabled(self, on: bool) -> None:
        if on == self.enabled:
            return
        self.enabled = on
        page = self.window.items_page
        if not on:
            self._stop.set()
            self._thread = None
            page.set_dev_status(None)
            return
        snap = self.window.store.snapshot
        if snap is None:
            page.set_dev_status(span("开发者：数据还没下载好，下载好后再打开", WARN, size=10))
            self.enabled = False
            return
        components = [i.id for i in snap.components()]
        built = [i for i in page.built_buttons]
        # 小窗已经在下载这些图标了；没下好的先请求一下，下次截图时就有了
        self.window.icons.prefetch_items(components + built)
        page.set_dev_status(dim("开发者：正在认装备栏…", 10))
        self._last = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop, components, built),
                                        name="tft-dev-items", daemon=True)
        self._thread.start()

    def _icons(self, ids: list[str]) -> dict:
        from tft_helper.dev.items import load_icon

        icons = {}
        for item in ids:
            icon = load_icon(self.icon_dir / f"{item_key(item).lower()}.png")
            if icon is not None:
                icons[item] = icon
        return icons

    def _run(self, stop: threading.Event, components: list[str], built: list[str]) -> None:
        try:
            from tft_helper.dev.items import ItemMatcher, count, region
        except ImportError as exc:   # 没装 OpenCV
            self._found.emit(None, None, f"开发者：认装备要用 OpenCV（{exc}）")
            return
        grabber: ScreenGrabber | None = None
        matcher: ItemMatcher | None = None
        try:
            while not stop.is_set():
                if matcher is None:
                    icons = self._icons(components + built)
                    if any(c in icons for c in components):
                        matcher = ItemMatcher(icons, components)
                window = self._find_window()
                if matcher is None:
                    status = "开发者：装备图标还没下载好"
                elif window is None or not window.foreground:
                    status = "开发者：没找到游戏窗口（或者游戏不在前台）"
                else:
                    import numpy as np

                    g = window.rect
                    left, top, right, bottom = region(g.width, g.height)
                    if grabber is None:
                        grabber = self._make_grabber()
                    image = np.asarray(grabber.grab(Rect(g.left + left, g.top + top, right - left, bottom - top)))
                    found = matcher.find(image, g.height)
                    counts = count(found)
                    have = {k: v for k, v in counts.items() if k in components}
                    done = {k: v for k, v in counts.items() if k not in components}
                    status = f"开发者：装备栏里认出 {sum(counts.values())} 件（每 {self.interval:.0f} 秒认一次）"
                    self._found.emit(have, done, status)
                    stop.wait(self.interval)
                    continue
                self._found.emit(None, None, status)
                stop.wait(self.interval)
        except Exception as exc:  # noqa: BLE001
            logger.exception("认装备出错")
            self._found.emit(None, None, f"开发者：认装备出错：{type(exc).__name__}: {exc}")
        finally:
            if grabber is not None:
                grabber.close()

    def _on_found(self, have: dict[str, int] | None, built: dict[str, int] | None, status: str) -> None:
        if not self.enabled:
            return
        page = self.window.items_page
        page.set_dev_status(dim(status, 10))
        if have is None or built is None:
            return
        if self._last != (have, built):
            self._last = (have, built)
            page.set_counts(have, built)
