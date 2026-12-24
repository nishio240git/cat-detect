"""物体検出モデル。

既定は Ultralytics の YOLO11n（COCO で学習済み）。COCO には cat（15番）と person（0番）が
入っているので、追加学習なしで猫と人を見分けられる。n は一番小さい版で、CPU でも
640px 1枚あたり数十〜百数十ミリ秒程度。GPU があれば device: "0" でさらに速くなる。
"""

from __future__ import annotations

import logging

import numpy as np

from .config import DetectorConfig
from .types import Detection

log = logging.getLogger(__name__)


class YoloDetector:
    def __init__(self, cfg: DetectorConfig, labels: list[str]):
        try:
            from ultralytics import YOLO
        except ImportError as e:  # pragma: no cover - 環境依存
            raise RuntimeError(
                "ultralytics が入っていません。`pip install -e .[yolo]` を実行してください"
            ) from e
        self.cfg = cfg
        self.model = YOLO(cfg.model)
        names: dict[int, str] = self.model.names
        wanted = set(labels)
        self.class_ids = [i for i, n in names.items() if n in wanted]
        missing = wanted - {names[i] for i in self.class_ids}
        if missing:
            log.warning("モデルに無いラベルがあります（無視します）: %s", sorted(missing))

    def detect(self, image: np.ndarray) -> list[Detection]:
        h, w = image.shape[:2]
        res = self.model.predict(
            image,
            conf=self.cfg.min_conf,
            imgsz=self.cfg.imgsz,
            device=self.cfg.device,
            classes=self.class_ids or None,
            verbose=False,
        )[0]
        out: list[Detection] = []
        for box, conf, cls in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist(), res.boxes.cls.tolist()):
            x1, y1, x2, y2 = box
            out.append(Detection(res.names[int(cls)], float(conf), (x1 / w, y1 / h, x2 / w, y2 / h)))
        return out


class NullDetector:
    """何も検出しない（カメラや配線だけ確かめたいとき用）。"""

    def detect(self, image: np.ndarray) -> list[Detection]:
        return []


def make_detector(cfg: DetectorConfig, labels: list[str]):
    if cfg.type == "yolo":
        return YoloDetector(cfg, labels)
    if cfg.type == "none":
        return NullDetector()
    raise ValueError(f"detector.type が不正です: {cfg.type}")
