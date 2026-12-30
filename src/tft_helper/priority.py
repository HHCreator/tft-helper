"""让本程序在后台“让着”游戏（yield_to_game 和大乱斗助手的 aram_helper/priority.py 一样，各放一份）。

- 进程优先级设为“低于正常”：游戏要用 CPU 时，Windows 总是先让游戏跑；
- 打开 Windows 的效率模式（EcoQoS，任务管理器里显示一片绿叶）：有大小核的 CPU 上，
  本程序尽量跑在小核上，把大核留给游戏。

take_turns 管的是自己这几个线程（界面、认画面、下载）怎么轮着跑，免得一个忙起来别的都等着。

只改本程序自己的进程，不碰游戏进程，也不需要管理员权限。
"""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS.ProcessPowerThrottling
_POWER_THROTTLING_VERSION = 1
_POWER_THROTTLING_EXECUTION_SPEED = 0x1

SWITCH_S = 0.001               # 几个线程都要跑 Python 时，隔这么久换一次人


def take_turns() -> None:
    """同一时刻只有一个线程能跑 Python。认画面时每调一次 OpenCV、文字识别都会先放手，再等别人让出来：别的线程正忙的话，
    默认要等 5 毫秒，Windows 上要等到下一次时钟中断，实际 15 毫秒多，看一眼画面几百次加起来就是好几秒。
    改成 1 毫秒，Windows 上再把本程序的时钟调细到 1 毫秒才真的管用（退出时系统自己收回）。"""
    sys.setswitchinterval(SWITCH_S)
    if sys.platform == "win32":
        import ctypes

        ctypes.WinDLL("winmm").timeBeginPeriod(1)


def yield_to_game() -> list[str]:
    """返回实际生效的设置，用来写日志。不是 Windows、或者系统不支持时跳过。"""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    applied = []
    if kernel32.SetPriorityClass(process, BELOW_NORMAL_PRIORITY_CLASS):
        applied.append("低优先级")
    else:
        logger.info("设置进程优先级失败：%s", ctypes.get_last_error())

    class PowerThrottlingState(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    set_info = getattr(kernel32, "SetProcessInformation", None)  # Windows 8 以后才有
    if set_info is not None:
        set_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        set_info.restype = wintypes.BOOL
        state = PowerThrottlingState(_POWER_THROTTLING_VERSION, _POWER_THROTTLING_EXECUTION_SPEED,
                                     _POWER_THROTTLING_EXECUTION_SPEED)
        if set_info(process, _PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)):
            applied.append("效率模式")
    return applied
