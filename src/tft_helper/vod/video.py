"""打开录像文件，按需要的间隔取画面（OpenCV 自带的解码器，mp4 / mkv / flv / mov 都行）。"""

from __future__ import annotations

from pathlib import Path
from typing import Generator, Iterable

from tft_helper.vod.hud import Frame


RUN_UP = 1.0                  # 秒：跳过去落在哪一帧会差一点，所以往前多退这么久，再一帧帧数到要的时间


class VideoError(RuntimeError):
    pass


class Video:
    def __init__(self, path: str | Path, start: float = 0.0, end: float | None = None) -> None:
        import cv2

        self.path = Path(path)
        self.start, self.end = start, end
        if not self.path.is_file():
            raise VideoError(f"找不到文件：{self.path}")
        capture = self._open()
        try:
            self.fps = float(capture.get(cv2.CAP_PROP_FPS)) or 30.0
            self.width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            self.height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            frames = float(capture.get(cv2.CAP_PROP_FRAME_COUNT))
            self.duration = frames / self.fps if frames > 0 else 0.0
        finally:
            capture.release()

    def _open(self):
        import cv2

        capture = cv2.VideoCapture(str(self.path))
        if not capture.isOpened():
            raise VideoError(f"打不开这个录像：{self.path.name}（不是视频文件，或者编码不支持）")
        return capture

    def frames(self) -> Generator[Frame, float, None]:
        """从 start 到 end 依次给出画面；每次 send(秒数) 说隔多久要下一帧。中间的帧只解码不转换，快很多。"""
        import cv2

        capture = self._open()
        begin = max(0.0, self.start - RUN_UP)
        try:
            if begin > 0:
                capture.set(cv2.CAP_PROP_POS_MSEC, begin * 1000)
            wanted, index = self.start, 0
            while capture.grab():
                t = float(capture.get(cv2.CAP_PROP_POS_MSEC)) / 1000
                if t <= 0 and index:      # 有些文件没有时间戳：按帧数算
                    t = begin + index / self.fps
                index += 1
                if self.end is not None and t > self.end:
                    return
                if t + 1e-6 < wanted:
                    continue
                ok, image = capture.retrieve()
                if not ok:
                    continue
                wait = yield Frame(cv2.cvtColor(image, cv2.COLOR_BGR2RGB), t)
                wanted = t + (wait or 0.2)
        finally:
            capture.release()

    def at(self, times: Iterable[float]) -> Generator[Frame, None, None]:
        """跳到这几个时间各取一帧（对准、出核对图用）。"""
        import cv2

        capture = self._open()
        try:
            for t in times:
                capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, image = capture.read()
                if ok:
                    yield Frame(cv2.cvtColor(image, cv2.COLOR_BGR2RGB), t)
        finally:
            capture.release()

    def spread(self, count: int, low: float = 0.05, high: float = 0.9) -> list[float]:
        """均匀分布在录像里的几个时间点。"""
        start, end = self.start, self.end if self.end is not None else self.duration
        span = max(0.0, end - start)
        return [start + span * (low + (high - low) * (i + 0.5) / count) for i in range(count)]
