"""python -m tft_helper            打开小窗
python -m tft_helper kit ...    MetaTFT 数据查询（同 tools/mtft.py）
python -m tft_helper data       试一下能不能连上 MetaTFT
"""

from __future__ import annotations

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
