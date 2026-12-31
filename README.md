# 云顶之弈助手（TFT Helper）

帮新手上手云顶之弈（TFT）的 Windows 置顶小窗，盖在游戏上面。数据来自 [MetaTFT](https://www.metatft.com/comps)，阵容再和 [tactics.tools](https://tactics.tools/) 对照，暂时只有中文界面。

- **阵容**：MetaTFT 的阵容榜（S/A/B/C/D 档、平均名次、前四率、升级节奏），旁边是 tactics.tools 的平均名次，可以换段位，搜手里已有的英雄或羁绊；
- **阵容详情**：主 C 出装、装备优先级、优先给谁带装备、每个等级的阵容和站位、每级平均搜几次牌、和主 C 合得来的英雄羁绊、
  要先解锁的英雄（史密奇还写着临时换谁能凑齐羁绊）、复制阵容代码；
- **装备**：点手里的散件和已经合好的装备，推荐能合出主 C / 主坦核心装备的阵容，写明现在合什么、哪些散件留着、剩下的合什么过渡装；
- **装备榜**：MetaTFT 的装备评级（成装、神器、光明装备、纹章）和适配英雄；对局里用成装、神器锻造器，选光明装备、纹章时，
  自动认出这几件，在每张卡片上显示评级和适配英雄；
- **海克斯**：MetaTFT 的海克斯强度榜，每张标着是装备、经济还是战力，和大量经济、延迟战力、优质装备这样的细标注；
  对局里海克斯三选一时，自动认出三张卡，在每张卡上方显示强度档和分类；
- **目标**：设一个目标阵容，局内一直看得到它的要点。

![小窗预览：阵容榜和段位菜单、阵容详情里的装备优先级和优先给谁带装备、各等级阵容和站位、装备页](docs/images/tft-overlay-preview.png)

## 下载使用

1. 到 [下载页](https://github.com/HHCreator/tft-helper/releases/latest) 下载最新的 `TftHelper-版本号-win64.zip`。
2. 解压到任意文件夹，双击里面的 `TftHelper.exe`。不用安装 Python，也不要管理员权限。支持 64 位 Windows 10 / 11。
   第一次打开时 Windows 可能提示“Windows 已保护你的电脑”：这是 Windows 对没有数字签名的新程序的提示，点“更多信息”→“仍要运行”。
3. 游戏设置里把显示模式改成 **窗口化**：全屏时别的程序可能截不到游戏画面，小窗和局内的评级也可能盖不到游戏上面。

![选装备时卡片上的评级和适配英雄，和小窗的装备榜（左边的游戏面板是画出来的示意图）](docs/images/item-ratings-preview.png)

小窗右上角的 **⋯** 菜单里有：局内显示海克斯、装备评级（开关）、保存识别截图、检查更新、打开下载页、卸载。
也可以双击程序文件夹里的 `卸载.bat` 卸载。详细说明见 [docs/TFT-HELPER.md](docs/TFT-HELPER.md)，压缩包里的 `使用说明.txt` 是简短版。

有新版本时，打开小窗会看到一条提示，点 **更新** 就自动下载、换好、重新打开（0.7.1 起；更早的版本要手动下载一次）。

以前这个助手是 [海克斯大乱斗助手](https://github.com/HHCreator/aram-hextech-helper) 里的原型（v0.5.1 打包在同一个压缩包里），
从 0.4.0 起是单独的软件。

## 安全与合规

- 不读写游戏内存、不注入、不模拟鼠标键盘、不改游戏文件，不需要管理员权限。
- 平时只截取游戏画面上的两条，在本机认出海克斯三选一、选装备时的名字（不上传），只显示 MetaTFT 的 **档位** 和装备的适配英雄，
  不显示胜率、平均名次，也不看你这一局的阵容：
  Riot 的 [TFT 开发者政策](https://support-developer.riotgames.com/hc/en-us/articles/22698732381587-Teamfight-Tactics) 不允许对局中的应用根据玩家当前的对局状态给建议。
- 其他内容是 MetaTFT 统计好的版本数据；“装备”页按你自己点的散件推荐阵容（手动输入，不认画面）。

## 开发

```bash
pip install -e ".[dev]"
python -m pytest -q                 # 界面测试在没有显示器的机器上用 QT_QPA_PLATFORM=offscreen
python -m tft_helper                # 打开小窗；加 --dev 打开开发者功能（选路、购买框标记、实时建议……，平时关着）
python tools/mtft.py comps --top 15 # 查 MetaTFT 数据（见 docs/METATFT-KIT.md）
python tools/mtft.py check          # 和 tactics.tools、TFT Academy 互相核对阵容强弱（公开版没有）
python tools/mtft.py pair 巴德     # 棋子搭配：和谁、和哪档羁绊、带什么最好；smeech 是史密奇路线
python tools/vod.py 录像.mp4        # 一局录像 → 每回合的变阵时间线（研究用，见 docs/VOD-KIT.md）
```

打包：`pip install -e ".[build]"` 后 `python -m PyInstaller packaging/TftHelper.spec --noconfirm`。
推送 `v` 开头的标签（和 `src/tft_helper/__init__.py` 里的版本号一致）时，GitHub Actions 自动打包、自检并发布到下载页。

## 许可证

[MIT](LICENSE)。

本项目不是 Riot Games、腾讯或 MetaTFT 的官方产品。
TFT Helper isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
