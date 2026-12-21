"""双击打开云顶之弈助手小窗（从源码运行）：

    py -m pip install -e .            # 第一次（装上 PySide6、httpx、截图和文字识别用的库）
    py tools\\tft_helper.pyw          # 或者直接双击这个文件（.pyw 不会弹黑色命令行窗口）
    py tools\\tft_helper.pyw --dev    # 打开开发者功能（认装备推荐阵容，见 docs/TFT-HELPER.md）

说明见 docs/TFT-HELPER.md。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tft_helper.ui.app import run  # noqa: E402

raise SystemExit(run())
