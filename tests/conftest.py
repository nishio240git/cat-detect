import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from cat_detect.types import Detection  # noqa: E402

# テスト用の「画像の色で答えが決まる」検出器。
# 赤っぽい画像=猫、青っぽい画像=人、緑=猫と人、黒=何もなし
RED, BLUE, GREEN, BLACK = (0, 0, 255), (255, 0, 0), (0, 255, 0), (0, 0, 0)


def solid(color, w=64, h=48):
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = color
    return img


class ColorDetector:
    CAT = Detection("cat", 0.9, (0.3, 0.5, 0.6, 0.9))
    PERSON = Detection("person", 0.8, (0.0, 0.0, 0.3, 1.0))

    def detect(self, image):
        b, g, r = image.reshape(-1, 3).mean(axis=0)
        if r > 128:
            return [self.CAT]
        if b > 128:
            return [self.PERSON]
        if g > 128:
            return [self.CAT, self.PERSON]
        return []


@pytest.fixture
def color_images(tmp_path):
    """名前順に 黒, 赤×5, 青, 赤×5 の画像フォルダ。"""
    seq = [BLACK] + [RED] * 5 + [BLUE] + [RED] * 5
    d = tmp_path / "imgs"
    d.mkdir()
    for i, c in enumerate(seq):
        cv2.imwrite(str(d / f"{i:03d}.png"), solid(c))
    return d
