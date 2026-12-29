"""取“选路”要用的数据：每个阵容的详情（MetaTFT），和 tactics.tools 的平均名次差多少。

阵容详情一共五六十个请求，第一次约 10 秒，之后走命令行工具的硬盘缓存（kit/cache.py，30 分钟）。
"""

from __future__ import annotations

from typing import Callable

from tft_helper.data.metatft import MetaTftClient
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import Planner

try:
    from tft_helper.kit.check import place_gaps
    from tft_helper.kit.sites import SiteError
except ImportError:             # 打包的程序里没有多网站核对（packaging/TftHelper.spec）：只用 MetaTFT 的
    place_gaps = None


def load_planner(
    client: MetaTftClient, snap: Snapshot, *, fresh: bool = False, progress: Callable[[int, int], None] | None = None,
) -> tuple[Planner, str]:
    """返回 (Planner, 要提醒的话)。MetaTFT 取不到时抛 MetaTftError；tactics.tools 取不到时照样能用，只是不核对。"""
    comps = snap.visible_comps()
    details = {}
    for i, comp in enumerate(comps):
        details[comp.id] = client.comp_details(comp.id, snap.cluster_id)
        if progress is not None:
            progress(i + 1, len(comps))
    if place_gaps is None:
        return Planner(snap, details), ""
    try:
        gaps, note = place_gaps(snap, fresh), ""
    except SiteError as exc:
        gaps, note = {}, f"没和 tactics.tools 核对：{exc}"
    return Planner(snap, details, gaps), note
