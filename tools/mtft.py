#!/usr/bin/env python3
"""MetaTFT（云顶之弈）数据查询工具，不用安装本项目也能直接运行（只需要 httpx）。

    python tools/mtft.py comps            # Windows：py tools\\mtft.py comps
    python tools/mtft.py -h               # 全部命令

用法和数据说明见 docs/METATFT-KIT.md。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tft_helper.kit.cli import main  # noqa: E402

raise SystemExit(main())
