"""在后台线程下载 MetaTFT 数据，用信号把结果交回界面线程。数据只放在内存里，不写硬盘。"""

from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.models import CompDetail
from tft_helper.data.snapshot import Snapshot, load_snapshot, parse_comp_detail

# MetaTFT 的阵容数据大约每小时更新一次
REFRESH_MS = 60 * 60 * 1000
RETRY_MS = 30 * 1000


class DataStore(QObject):
    loading = Signal()
    loaded = Signal(object)            # Snapshot
    failed = Signal(str)
    detail_loaded = Signal(str, object)   # 阵容 id, CompDetail
    detail_failed = Signal(str, str)

    def __init__(self, client_factory: Callable[[], MetaTftClient] = MetaTftClient, lang: str = "zh_cn") -> None:
        super().__init__()
        self._factory = client_factory
        self.lang = lang
        self.snapshot: Snapshot | None = None
        self._details: dict[str, CompDetail] = {}
        self._pending: set[str] = set()
        self._busy = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)

    # ---- 整份数据 ----
    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.loading.emit()
        threading.Thread(target=self._load, name="metatft-load", daemon=True).start()

    def _load(self) -> None:
        try:
            with self._factory() as client:
                snap = load_snapshot(client, self.lang)
        except MetaTftError as exc:
            self._finish(None, str(exc))
        except Exception as exc:  # noqa: BLE001 — 接口改版等意外也不能让后台线程悄悄死掉
            self._finish(None, f"数据整理出错（MetaTFT 可能改版了）：{type(exc).__name__}: {exc}")
        else:
            self._finish(snap, "")

    def _finish(self, snap: Snapshot | None, error: str) -> None:
        # 在后台线程里发信号，Qt 会排队交给界面线程处理
        self._busy = False
        if snap is not None:
            self.loaded.emit(snap)
        else:
            self.failed.emit(error)

    def accept(self, snap: Snapshot) -> None:
        """界面线程收到 loaded 后调用：换上新数据，安排下次刷新。"""
        if self.snapshot is None or snap.cluster_id != self.snapshot.cluster_id:
            self._details.clear()
        self.snapshot = snap
        self._timer.start(REFRESH_MS)

    def retry_later(self) -> None:
        self._timer.start(RETRY_MS)

    # ---- 单个阵容的详情 ----
    def detail(self, comp_id: str) -> CompDetail | None:
        return self._details.get(comp_id)

    def request_detail(self, comp_id: str) -> None:
        if comp_id in self._details:
            self.detail_loaded.emit(comp_id, self._details[comp_id])
            return
        if comp_id in self._pending or self.snapshot is None:
            return
        self._pending.add(comp_id)
        cluster = self.snapshot.cluster_id
        threading.Thread(target=self._load_detail, args=(comp_id, cluster), name="metatft-detail", daemon=True).start()

    def _load_detail(self, comp_id: str, cluster: int) -> None:
        try:
            with self._factory() as client:
                detail = parse_comp_detail(client.comp_details(comp_id, cluster), comp_id)
        except MetaTftError as exc:
            self._pending.discard(comp_id)
            self.detail_failed.emit(comp_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._pending.discard(comp_id)
            self.detail_failed.emit(comp_id, f"{type(exc).__name__}: {exc}")
        else:
            self._details[comp_id] = detail
            self._pending.discard(comp_id)
            self.detail_loaded.emit(comp_id, detail)
