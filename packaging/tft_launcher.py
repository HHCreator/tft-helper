"""PyInstaller 的入口：双击 TftHelper.exe 就打开云顶之弈助手的小窗（见 packaging/TftHelper.spec）。"""

import sys

from tft_helper.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
