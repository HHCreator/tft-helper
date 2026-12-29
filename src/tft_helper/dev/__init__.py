"""开发者功能：只给开发者自己用，从源码运行时加 --dev（或者设置环境变量 TFT_HELPER_DEV=1）才有。

- features.py / items.py：认出游戏画面里装备栏的装备，自动填进“装备”页；
- follow.py：选路的算法，手里的英雄、装备、海克斯最指着哪几条路；
- routes_page.py：“选路”页；routes_cli.py：同样的选路，命令行用（tools/mtft.py route）；
- routes.py：每条路的数据、追到的概率、预计名次，和原来的选路（先按装备筛，留着对照）；routes_load.py：取数；
- coach.py / tips.py：跟着一局打，首选换不换、为什么换、什么时候提醒什么；
- watch.py / live_page.py：自己看对局画面，“实时”页；journal.py 把每一局记在自己电脑上，replay.py 拿认过的录像当成正在打的放；
- shop.py / shop_marks.py：在购买框上标出已有的棋子、这一局的合奏棋子，“合奏”页；
- collab_groups.py：合奏每局从哪几组里抽一组（改版以后要对一遍）；
- shopbar.py：购买框在画面哪里、几费怎么看，录像识别（tft_helper.vod）也用。

公开发布的 TftHelper.exe 里没有这个包（packaging/TftHelper.spec 把它排除了）：Riot 的规定不允许第三方软件按玩家
当前的对局状态给出建议，也不批准提供实时动态信息的软件（https://support-developer.riotgames.com/hc/en-us/articles/22698732381587-Teamfight-Tactics）。
这里不导入任何东西：命令行那几个文件不需要 PySide6。
"""
