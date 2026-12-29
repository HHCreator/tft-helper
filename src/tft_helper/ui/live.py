"""在后台线程里不停地看游戏画面（vision/watcher.py），认出的海克斯、装备用信号交回界面线程。

截图和文字识别都在这个线程里做，界面不会卡。关掉“局内显示海克斯、装备评级”时线程停下，文字识别引擎也放掉。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from tft_helper.data.snapshot import Snapshot
from tft_helper.vision.augments import AugmentIndex
from tft_helper.vision.items import ItemIndex
from tft_helper.vision.screen import window_rect
from tft_helper.vision.watcher import AugmentView, AugmentWatcher

logger = logging.getLogger(__name__)


class ScreenWorker(QObject):
    """在自己的线程里反复 poll()，结果和上次不一样才发 changed。

    make_watcher 在那个线程里调用，返回的东西有 poll() 和 close()；view 是结果的类型，空着就是什么都没有，note 写原因。"""

    changed = Signal(object)

    def __init__(self, make_watcher: Callable[[], Any], view: Callable[..., Any], name: str) -> None:
        super().__init__()
        self._make = make_watcher
        self._empty = view
        self._name = name
        self.view = view()
        self.watcher: Any = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name=self._name, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        thread, self._thread = self._thread, None
        self._stop.set()
        if thread is not None:
            thread.join(timeout)
        self.view = self._empty()
        self.changed.emit(self.view)

    def _run(self, stop: threading.Event) -> None:
        watcher = self._make()
        self.watcher = watcher
        last: Any = None
        try:
            while not stop.is_set():
                try:
                    view = watcher.poll()
                except Exception as exc:  # noqa: BLE001 — 任何意外都不能让线程悄悄死掉
                    logger.exception("局内识别出错")
                    view = self._empty(note=f"识别出错：{type(exc).__name__}: {exc}")
                if stop.is_set():
                    break
                if view != last:
                    last = view
                    self.view = view
                    self.changed.emit(view)
                stop.wait(view.next_poll)
        finally:
            watcher.close()


class AugmentWorker(ScreenWorker):
    """局内认海克斯、装备，changed 带的是 AugmentView。"""

    def __init__(self, make_watcher: Callable[..., AugmentWatcher] = AugmentWatcher) -> None:
        super().__init__(lambda: make_watcher(lambda: self.index, items=lambda: self.items, cover=lambda: window_rect(self.window)),
                         AugmentView, "tft-augments")
        self.index: AugmentIndex | None = None
        self.items: ItemIndex | None = None
        self.window = 0      # 小窗的窗口句柄：它盖着的地方认不出来，后台线程要知道它在哪

    def set_snapshot(self, snap: Snapshot) -> None:
        """数据下载好（或者换了赛季）时换一份名称索引。在界面线程里调用；后台线程下次轮询时用新的。"""
        self.index = AugmentIndex(snap.augments.values(), snap.en_names)
        self.items = ItemIndex(snap.items.values(), snap.en_names)
