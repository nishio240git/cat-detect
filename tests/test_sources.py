import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from cat_detect.config import SourceConfig
from cat_detect.sources import (
    Esp32Source,
    ImageDirSource,
    RtspSource,
    VideoSource,
    build_rtsp_url,
    redact_url,
)
from conftest import BLACK, RED, solid


def test_build_rtsp_url_escapes_credentials():
    cfg = SourceConfig(type="rtsp", rtsp_host="192.168.1.60", rtsp_user="cam", rtsp_password="p@ss:w/rd")
    url = build_rtsp_url(cfg)
    assert url == "rtsp://cam:p%40ss%3Aw%2Frd@192.168.1.60:554/stream2"
    assert "p%40ss" not in redact_url(url) and redact_url(url).startswith("rtsp://cam:***@192.168.1.60")


def test_build_rtsp_url_requires_host():
    with pytest.raises(ValueError):
        build_rtsp_url(SourceConfig(type="rtsp"))


def test_rtsp_url_override():
    assert build_rtsp_url(SourceConfig(rtsp_url="rtsp://x/y")) == "rtsp://x/y"


class FakeCap:
    def __init__(self, n_frames, opened=True):
        self.n = n_frames
        self.opened = opened

    def isOpened(self):
        return self.opened

    def grab(self):
        if self.n <= 0:
            return False
        self.n -= 1
        return True

    def retrieve(self):
        return True, solid(RED)

    def release(self):
        pass


def test_rtsp_reconnects_and_throttles():
    caps = iter([FakeCap(0, opened=False), FakeCap(60), FakeCap(1000)])
    opened = []
    clock = SimpleNamespace(t=0.0)

    def opener(url):
        opened.append(url)
        return next(caps)

    def tick():
        clock.t += 0.1  # 10fps のカメラ
        return clock.t

    src = RtspSource(SourceConfig(type="rtsp", rtsp_host="h", fps=2), opener=opener, sleep=lambda s: None, clock=tick)
    frames = []
    for f in src.frames():
        frames.append(f)
        if len(frames) >= 20:
            break
    assert len(opened) == 3  # 失敗→成功→途切れて再接続
    gaps = np.diff([f.t for f in frames])
    assert gaps.min() >= 0.49  # 2fps に間引かれている


def test_image_dir_source(color_images):
    frames = list(ImageDirSource(SourceConfig(type="images", path=str(color_images), fps=2)).frames())
    assert len(frames) == 12
    assert frames[1].t == pytest.approx(0.5)


def test_video_source_uses_video_time(tmp_path):
    path = tmp_path / "v.mp4"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (64, 48))
    for i in range(90):  # 3秒
        w.write(solid(RED if i >= 30 else BLACK))
    w.release()
    frames = list(VideoSource(SourceConfig(type="video", path=str(path), fps=3)).frames())
    assert len(frames) == 9
    assert frames[-1].t == pytest.approx(80 / 30, abs=0.01)


@pytest.fixture
def mock_esp32(tmp_path):
    from mock_esp32 import MockEsp32, serve

    p = tmp_path / "a.png"
    cv2.imwrite(str(p), solid(RED))
    dev = MockEsp32([p], token="secret", motion="always")
    srv = serve(dev, "127.0.0.1", 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield dev, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_esp32_source_captures(mock_esp32):
    dev, url = mock_esp32
    src = Esp32Source(SourceConfig(type="esp32", url=url, fps=50))
    frames = []
    for f in src.frames():
        frames.append(f)
        if len(frames) == 3:
            break
    assert frames[0].image.shape == (48, 64, 3)
    assert frames[0].motion is True


def test_esp32_source_waits_for_pir(mock_esp32):
    dev, url = mock_esp32
    dev.motion_mode = "never"
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 3:
            dev.motion_mode = "always"

    src = Esp32Source(SourceConfig(type="esp32", url=url, fps=50, status_poll_sec=0.3), sleep=sleep)
    f = next(iter(src.frames()))
    assert sleeps[:3] == [0.3, 0.3, 0.3]
    assert f.image is not None
