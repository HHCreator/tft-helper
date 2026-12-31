"""云顶之弈（TFT）助手：盖在游戏上的置顶小窗，阵容、出装、装备合成、装备和海克斯的评级，数据来自 MetaTFT。

以前和海克斯大乱斗助手（HHCreator/aram-hextech-helper）放在同一个仓库、同一个压缩包里，
从 0.4.0 起是单独的软件（HHCreator/tft-helper）：单独下载、检查更新、卸载。
"""

import os

# numpy 算矩阵时默认每个 CPU 核开一个线程，算完还要空转一会儿。我们的矩阵都很小，多开只是和游戏抢 CPU。要在导入 numpy 以前写好
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.7.2"
