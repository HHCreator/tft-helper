#!/usr/bin/env python3
"""云顶之弈录像识别：一局录像 → 每回合的数据和变阵时间线。不用安装本项目也能直接运行。

    python tools/vod.py 录像.mp4            # Windows：py tools\\vod.py 录像.mp4
    python tools/vod.py 录像.mp4 --check     # 先看位置对不对
    python tools/vod.py -h                  # 全部参数

要先装：pip install httpx numpy Pillow rapidocr_onnxruntime。用法见 docs/VOD-KIT.md。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tft_helper.vod.cli import main  # noqa: E402

raise SystemExit(main())
