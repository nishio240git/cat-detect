"""散水した・見送った瞬間を画像と JSON Lines で残す（あとで誤検知を見直すため）。"""

from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

import cv2
import numpy as np

from .decision import Result
from .types import Detection

log = logging.getLogger(__name__)

COLORS = {"cat": (0, 200, 255), "person": (0, 0, 255)}


def draw(image: np.ndarray, dets: list[Detection], roi: list[float] | None = None) -> np.ndarray:
    out = image.copy()
    h, w = out.shape[:2]
    if roi is not None:
        x1, y1, x2, y2 = roi
        cv2.rectangle(out, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (255, 255, 0), 1)
    for d in dets:
        x1, y1, x2, y2 = d.box
        p1, p2 = (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h))
        color = COLORS.get(d.label, (0, 255, 0))
        cv2.rectangle(out, p1, p2, color, 2)
        cv2.putText(out, f"{d.label} {d.conf:.2f}", (p1[0], max(12, p1[1] - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
    return out


class EventLog:
    def __init__(self, save_dir: str, save_images: bool = True, roi: list[float] | None = None):
        self.dir = Path(save_dir)
        self.save_images = save_images
        self.roi = roi
        self.dir.mkdir(parents=True, exist_ok=True)

    def record(self, kind: str, result: Result, image: np.ndarray, dets: list[Detection], extra: dict | None = None) -> Path | None:
        now = dt.datetime.now()
        img_path = None
        if self.save_images:
            img_path = self.dir / f"{now:%Y%m%d_%H%M%S_%f}_{kind}.jpg"
            cv2.imwrite(str(img_path), draw(image, dets, self.roi))
        entry = {
            "time": now.isoformat(timespec="seconds"),
            "kind": kind,
            "reason": result.reason,
            "detections": [{"label": d.label, "conf": round(d.conf, 3), "box": [round(v, 4) for v in d.box]} for d in dets],
            "image": img_path.name if img_path else None,
            **(extra or {}),
        }
        with open(self.dir / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return img_path
