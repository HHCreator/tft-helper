"""在后台线程里不停地看游戏画面（vision/watcher.py），认出的海克斯用信号交回界面线程。

截图和文字识别都在这个线程里做，界面不会卡。关掉“海克斯强度档”时线程停下，文字识别引擎也放掉。
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from tft_helper.data.models import Augment
from tft_helper.vision.augments import AugmentIndex
from tft_helper.vision.watcher import AugmentView, AugmentWatcher

logger = logging.getLogger(__name__)

# 两次看画面之间隔多久：卡片在屏幕上时快一点（刷新了一张能马上跟上）。真正的文字识别没这么频繁，见 watcher.py
POLL_S = 0.5
POLL_SHOWING_S = 0.35


class AugmentWorker(QObject):
    changed = Signal(object)   # AugmentView

    def __init__(self, make_watcher: Callable[[Callable[[], AugmentIndex | None]], AugmentWatcher] = AugmentWatcher) -> None:
        super().__init__()
        self._make_watcher = make_watcher
        self.index: AugmentIndex | None = None
        self.view = AugmentView()
        self.watcher: AugmentWatcher | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set_augments(self, augments: Iterable[Augment]) -> None:
        """数据下载好（或者换了赛季）时换一份名称索引。在界面线程里调用；后台线程下次轮询时用新的。"""
        self.index = AugmentIndex(augments)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="tft-augments", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        thread, self._thread = self._thread, None
        self._stop.set()
        if thread is not None:
            thread.join(timeout)
        self.view = AugmentView()
        self.changed.emit(self.view)

    def _run(self, stop: threading.Event) -> None:
        watcher = self._make_watcher(lambda: self.index)
        self.watcher = watcher
        last: AugmentView | None = None
        try:
            while not stop.is_set():
                try:
                    view = watcher.poll()
                except Exception as exc:  # noqa: BLE001 — 任何意外都不能让线程悄悄死掉
                    logger.exception("识别海克斯出错")
                    view = AugmentView(note=f"识别出错：{type(exc).__name__}: {exc}")
                if stop.is_set():
                    break
                if view != last:
                    last = view
                    self.view = view
                    self.changed.emit(view)
                stop.wait(POLL_SHOWING_S if view.visible else POLL_S)
        finally:
            watcher.close()
