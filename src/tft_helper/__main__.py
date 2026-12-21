"""python -m tft_helper              打开小窗（打包后的 TftHelper.exe 双击就是这个）
python -m tft_helper --dev        打开小窗，带开发者功能（认装备推荐阵容；只在从源码运行时有，打包的 exe 里没有）
python -m tft_helper kit ...      MetaTFT 数据查询（同 tools/mtft.py）
python -m tft_helper data         试一下能不能连上 MetaTFT
python -m tft_helper --self-test  检查界面能不能正常加载（打包后在 CI 里跑）
"""

from __future__ import annotations

import os
import sys


def check_data() -> int:
    from tft_helper.data import MetaTftClient, MetaTftError, load_snapshot

    try:
        with MetaTftClient() as client:
            snap = load_snapshot(client)
    except MetaTftError as exc:
        print(f"连不上 MetaTFT：{exc}")
        return 1
    print(f"OK：{snap.set_name} {snap.patch}，{len(snap.comps)} 个阵容，{len(snap.augments)} 个海克斯，样本 {snap.total_boards:,}")
    for warning in snap.warnings:
        print("注意：" + warning)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    for stream in ("stdout", "stderr"):
        if getattr(sys, stream) is None:  # 打包成窗口程序时没有控制台，第三方库 print 时不能崩
            setattr(sys, stream, open(os.devnull, "w", encoding="utf-8"))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if "--self-test" in args:
        from tft_helper.selftest import run as self_test

        return self_test()
    if args and args[0] == "kit":
        from tft_helper.kit.cli import main as kit_main

        return kit_main(args[1:])
    if args and args[0] == "data":
        return check_data()
    if args and args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    from tft_helper.ui.app import run

    return run([sys.argv[0], *args])


if __name__ == "__main__":
    raise SystemExit(main())
