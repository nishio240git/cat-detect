import threading

import cv2
import pytest

from cat_detect.app import Runner
from cat_detect.config import Config, SprayConfig
from cat_detect.decision import Action
from cat_detect.events import EventLog
from cat_detect.sources import ImageDirSource
from cat_detect.sprayer import DryRunSprayer, HttpSprayer
from conftest import RED, ColorDetector, solid


@pytest.fixture
def device(tmp_path):
    from mock_esp32 import MockEsp32, serve

    p = tmp_path / "a.png"
    cv2.imwrite(str(p), solid(RED))
    dev = MockEsp32([p], token="secret")
    srv = serve(dev, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield dev, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_http_sprayer(device):
    dev, url = device
    s = HttpSprayer(SprayConfig(mode="http", url=url, token="secret"))
    assert s.spray(1500) is True
    assert dev.sprays[-1]["ms"] == 1500
    assert s.spray(1500) is False  # 端末側の最短間隔で 429
    assert s.stop() is True


def test_http_sprayer_clamped_and_token(device):
    dev, url = device
    assert HttpSprayer(SprayConfig(mode="http", url=url, token="wrong")).spray(1000) is False
    assert HttpSprayer(SprayConfig(mode="http", url=url, token="secret")).spray(99999) is True
    assert dev.sprays[-1]["ms"] == 5000


def test_http_sprayer_unreachable():
    assert HttpSprayer(SprayConfig(mode="http", url="http://127.0.0.1:9", timeout_sec=0.5)).spray(100) is False


def test_runner_end_to_end(color_images, tmp_path):
    cfg = Config()
    cfg.source.type = "images"
    cfg.source.path = str(color_images)
    cfg.source.fps = 1
    cfg.decision.block_hold_sec = 3
    cfg.decision.cooldown_sec = 60
    sprayer = DryRunSprayer()
    events = EventLog(str(tmp_path / "ev"), True)
    runner = Runner(cfg, ImageDirSource(cfg.source), ColorDetector(), sprayer, events)
    actions = []
    runner.run(on_result=lambda f, r: actions.append(r.action))
    # 黒, 赤赤赤(散水) 赤赤(クールダウン), 青(人), 赤×5 (人の後3秒は撒かない→クールダウン)
    assert actions[:4] == [Action.IDLE, Action.WATCHING, Action.WATCHING, Action.SPRAY]
    assert actions[6] is Action.BLOCKED
    assert sprayer.count == 1  # クールダウン60秒以内なので1回だけ
    assert (tmp_path / "ev" / "events.jsonl").read_text(encoding="utf-8").count('"spray"') == 1
    assert len(list((tmp_path / "ev").glob("*_spray.jpg"))) == 1


def test_runner_with_mock_esp32_http(device, color_images):
    dev, url = device
    cfg = Config()
    cfg.decision.cooldown_sec = 0
    cfg.decision.max_sprays_per_hour = 100
    cfg.decision.required_hits = 1
    cfg.decision.window_frames = 1
    src = ImageDirSource(cfg.source.__class__(type="images", path=str(color_images), fps=1))
    runner = Runner(cfg, src, ColorDetector(), HttpSprayer(SprayConfig(mode="http", url=url, token="secret")))
    runner.run()
    # PC 側はクールダウン0でも、端末側の最短間隔(10秒)で2回目以降は 429 になる
    assert len(dev.sprays) == 1
    assert runner.stats.failed_sprays >= 1
