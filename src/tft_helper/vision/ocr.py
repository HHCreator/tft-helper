"""文字识别（OCR）：RapidOCR（PaddleOCR 模型的 ONNX 版本，模型随程序一起打包，运行时不下载）。

和大乱斗助手的 aram_helper/vision/ocr.py 是同一套省 CPU 的设置（两个软件互不依赖，各放一份）：
RapidOCR 默认会把所有 CPU 核都用上，推理结束后线程还会空转一阵子，和游戏抢 CPU。这里改成
最多用 OCR_THREADS 个线程、不空转、不跑文字方向分类（卡片标题都是横的）、检测时不把截图放大
（默认会把短边放大到 736，我们的横带只有两三百像素高，放大后计算量是原图的好几倍）。
RapidOCR 处理图片时用的 OpenCV 也会按 CPU 核数开一组线程，我们的图很小，用一个就够了。

只处理我们自己截下来的图片，不碰游戏进程。引擎加载后占几十 MB 内存，不用时（离开对局）
调用 release_engine() 放掉，下一局再加载（一两秒）。
"""

from __future__ import annotations

import inspect
import sys
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Protocol, Sequence

import numpy as np
from PIL import Image

# 文字识别最多用几个 CPU 线程
OCR_THREADS = 2
# 检测时图片最长边的上限：不放大，只有超过这个尺寸（比如 4K 屏）才缩小
DET_MAX_SIDE = 2000
# 创建时要临时换掉 RapidOCR 的两个函数（见 _tuned_rapidocr）：两个线程同时创建会互相把对方的设置换回去
_creating = threading.Lock()


@dataclass(frozen=True)
class OcrLine:
    """一行文字和它在输入图片里的位置（像素）。"""

    text: str
    x: float
    y: float
    w: float
    h: float
    score: float = 1.0

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


class OcrEngine(Protocol):
    name: str

    def recognize(self, image: Image.Image) -> list[OcrLine]: ...


class OcrUnavailable(RuntimeError):
    pass


def release_engine(engine: Any) -> None:
    """不用了：有 close() 的调一下，其余的交给垃圾回收（模型占的内存随之释放）。"""
    close = getattr(engine, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001
            pass


def tune_rapid_config(config: dict[str, Any]) -> dict[str, Any]:
    """改 RapidOCR 读到的 config.yaml（1.2.x 和 1.4.x 的写法都兼容）。"""
    glob = config.get("Global") or {}
    for key in ("use_angle_cls", "use_cls"):
        if key in glob:
            glob[key] = False
    # 默认宽高比超过 8 时，1.2.x 会跳过文字检测、把整张图当成一行字，1.4.x 会在上下补一大块空白；
    # 我们的横带又宽又扁，两种处理都不要
    glob["width_height_ratio"] = -1
    det = config.get("Det") or {}
    det["limit_type"] = "max"
    det["limit_side_len"] = DET_MAX_SIDE
    for section in ("Global", "Det", "Cls", "Rec"):
        part = config.get(section) or {}
        if "intra_op_num_threads" in part:
            part["intra_op_num_threads"] = OCR_THREADS
        if "inter_op_num_threads" in part:
            part["inter_op_num_threads"] = 1
    return config


def limit_opencv_threads() -> None:
    try:
        import cv2

        cv2.setNumThreads(1)
    except Exception:  # noqa: BLE001
        pass


def quiet_session_options(options: Any) -> Any:
    import onnxruntime as ort

    options = options if options is not None else ort.SessionOptions()
    options.intra_op_num_threads = OCR_THREADS
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # 推理结束后线程不要空转等活，空转会一直占着 CPU
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return options


@contextmanager
def _tuned_rapidocr(rapid_class: type) -> Iterator[None]:
    """创建 RapidOCR 期间，替换它读配置和建推理会话的两个函数。只影响 RapidOCR 自己。"""
    import onnxruntime as ort

    original_session = ort.InferenceSession

    class QuietSession(original_session):  # type: ignore[misc, valid-type]
        def __init__(self, path_or_bytes, sess_options=None, providers=None, provider_options=None, **kwargs):
            super().__init__(path_or_bytes, sess_options=quiet_session_options(sess_options),
                             providers=providers, provider_options=provider_options, **kwargs)

    patched: list[tuple[Any, str, Any]] = []
    for name, module in list(sys.modules.items()):
        if module is not None and name.startswith("rapidocr_onnxruntime"):
            if getattr(module, "InferenceSession", None) is original_session:
                patched.append((module, "InferenceSession", original_session))
                module.InferenceSession = QuietSession
    main_module = inspect.getmodule(rapid_class)
    original_read = getattr(main_module, "read_yaml", None)
    if original_read is not None:
        patched.append((main_module, "read_yaml", original_read))
        main_module.read_yaml = lambda *a, **kw: tune_rapid_config(original_read(*a, **kw))
    try:
        yield
    finally:
        for module, attr, value in patched:
            setattr(module, attr, value)


class RapidOcrEngine:
    name = "rapid"

    def __init__(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise OcrUnavailable("没有安装文字识别（rapidocr_onnxruntime）") from exc
        limit_opencv_threads()
        try:
            with _creating, _tuned_rapidocr(RapidOCR):
                self._ocr = RapidOCR()
        except Exception as exc:  # noqa: BLE001 — 模型文件缺了、onnxruntime 加载失败等
            raise OcrUnavailable(f"文字识别加载失败：{type(exc).__name__}: {exc}") from exc
        # RapidOCR 1.4.x 叫 text_rec，1.2.x 叫 text_recognizer
        self._rec = getattr(self._ocr, "text_rec", None) or getattr(self._ocr, "text_recognizer", None)

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        result, _ = self._ocr(np.asarray(image.convert("RGB")))
        lines = []
        for box, text, score in result or []:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            lines.append(OcrLine(str(text), min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys), float(score)))
        return lines

    def read_rows(self, crops: Sequence[np.ndarray]) -> list[tuple[str, float]]:
        """每张小图（RGB）正好一行字：只认不找，一张几毫秒，比 recognize() 快很多。返回 (文字, 分数)。"""
        result = self._rec([np.ascontiguousarray(c) for c in crops])[0] if crops else []
        # 字隔得开时会认成全角的“１０／１０”，一律换成半角
        return [(unicodedata.normalize("NFKC", str(r[0])), float(r[1])) for r in result]


def create_engine() -> OcrEngine:
    return RapidOcrEngine()
