"""本物の YOLO で猫と人を見分けられるかの確認。

ultralytics と samples/（tools/fetch_samples.py で用意）がある環境でだけ動く。
"""

from pathlib import Path

import pytest

pytest.importorskip("ultralytics")

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "cat").exists(), reason="samples/ がない（tools/fetch_samples.py で用意）")


@pytest.fixture(scope="module")
def detector():
    from cat_detect.config import DetectorConfig
    from cat_detect.detector import YoloDetector

    return YoloDetector(DetectorConfig(), ["cat", "person"])


def _labels(detector, path, conf=0.5):
    import cv2

    return {d.label for d in detector.detect(cv2.imread(str(path))) if d.conf >= conf}


def test_cats_found(detector):
    for p in sorted((SAMPLES / "cat").glob("*.jpg")):
        assert "cat" in _labels(detector, p), p.name


def test_cat_and_person(detector):
    for p in sorted((SAMPLES / "cat_and_person").glob("*.jpg")):
        assert "person" in _labels(detector, p, conf=0.35), p.name


def test_no_cat(detector):
    for p in sorted((SAMPLES / "no_cat").glob("*.jpg")):
        assert "cat" not in _labels(detector, p), p.name
