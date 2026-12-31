"""几个线程轮着跑（priority.py）：有一个一直在算的时候，别的放手以后要很快拿得回来。"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from statistics import median

import pytest

from tft_helper import priority


def test_small_matrices_use_one_thread():
    """numpy 默认每个核开一个线程算矩阵，算完还空转：和游戏抢 CPU，电脑忙的时候几个线程互相等，反而慢好几倍。"""
    code = "import sys, tft_helper; assert 'numpy' not in sys.modules; import os, numpy as n; a = n.ones((900, 900)); a @ a; print(os.environ['OPENBLAS_NUM_THREADS'], len(os.listdir('/proc/self/task')) if os.name == 'posix' else 1)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split() == ["1", "1"]


def turns(times: int = 60) -> float:
    """有个线程一直在算 Python：另一个放手再拿回来，中间数要等几秒。"""
    stop = False

    def busy() -> None:
        n = 0
        while not stop:
            n += 1

    other = threading.Thread(target=busy, daemon=True)
    other.start()
    waits = []
    for _ in range(times):
        began = time.perf_counter()
        time.sleep(0)                    # 放手，马上又要
        waits.append(time.perf_counter() - began)
    stop = True
    other.join()
    return median(waits)


@pytest.fixture
def quick():
    before = sys.getswitchinterval()
    priority.take_turns()
    yield
    sys.setswitchinterval(before)


def test_a_busy_thread_does_not_hold_the_others_up(quick):
    """Python 默认 5 毫秒才换一次人，Windows 上实际要等 15 毫秒多：看一眼画面要放手几百次，后台一忙就慢成好几秒。"""
    waited = turns()
    print(f"等 {waited * 1000:.2f} 毫秒")
    assert waited < 0.004
