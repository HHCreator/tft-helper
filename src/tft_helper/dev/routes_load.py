"""取“选路”要用的数据：每个阵容的详情（MetaTFT）、和 tactics.tools 的平均名次差多少、谁和谁一起上更好。

阵容详情一共五六十个请求，第一次约 10 秒，之后走命令行工具的硬盘缓存（kit/cache.py，30 分钟）。
搭配数据（data/pairs.py，只用 tactics.tools 的那份）要一百来个小请求：先用本机存好的，没有、旧了再由 renew_pairs 去取。
"""

from __future__ import annotations

import logging
from typing import Callable

from tft_helper.data.metatft import MetaTftClient
from tft_helper.data.pairs import fetch_pairs, load_pairs, pairs_due
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import SiteError, place_gaps
from tft_helper.dev.routes import Planner

logger = logging.getLogger(__name__)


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
    try:
        gaps, note = place_gaps(snap, fresh), ""
    except SiteError as exc:
        gaps, note = {}, f"没和 tactics.tools 核对：{exc}"
    return Planner(snap, details, gaps, load_pairs(snap)), note


def renew_pairs(planner: Planner) -> Planner | None:
    """本机的搭配数据没有、旧了，就取一份新的（十几秒，别在界面线程里跑），返回换好的 Planner；不用换、没取到是 None。"""
    if not pairs_due(planner.pairs, early=False):
        return None
    pairs, problems = fetch_pairs(planner.snap, early=False)
    if problems:
        logger.warning("搭配数据没取到：%s", "；".join(problems))
    return planner.paired(pairs) if pairs.final else None
