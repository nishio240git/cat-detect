import json
import threading
import urllib.request

import cv2
import pytest

from cat_detect.config import Config
from cat_detect.events import EventLog
from cat_detect.server import FrameJudge, serve
from conftest import BLACK, BLUE, RED, ColorDetector, solid


def jpeg(color):
    return cv2.imencode(".jpg", solid(color))[1].tobytes()


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 0.4
        return self.t


def make_judge(mode="reply", tmp_path=None):
    cfg = Config()
    cfg.spray.mode = mode
    events = EventLog(str(tmp_path / "ev")) if tmp_path else None
    return FrameJudge(cfg, ColorDetector(), events, clock=Clock()), cfg


def test_judge_sprays_after_three_cat_frames():
    judge, cfg = make_judge()
    r = [judge.judge(jpeg(RED), meta={"seq": str(i)}) for i in range(3)]
    assert [x["action"] for x in r] == ["watching", "watching", "spray"]
    assert r[-1]["spray"] is True and r[-1]["spray_ms"] == cfg.spray.duration_ms
    assert r[0]["continue"] is True and r[-1]["continue"] is False
    # 次に起きたときはクールダウン中
    again = [judge.judge(jpeg(RED)) for _ in range(3)]
    assert again[-1]["action"] == "cooldown" and again[-1]["spray"] is False


def test_judge_dry_run_never_instructs():
    judge, _ = make_judge("dry_run")
    r = [judge.judge(jpeg(RED)) for _ in range(3)]
    assert r[-1]["action"] == "spray" and r[-1]["spray"] is False


def test_judge_person_stops():
    judge, _ = make_judge()
    r = judge.judge(jpeg(BLUE))
    assert r["action"] == "blocked" and r["continue"] is False


def test_judge_devices_are_separate():
    judge, _ = make_judge()
    for _ in range(2):
        judge.judge(jpeg(RED), device="a")
    assert judge.judge(jpeg(RED), device="b")["action"] == "watching"
    assert judge.judge(jpeg(RED), device="a")["action"] == "spray"


def test_judge_saves_first_frame_of_wake(tmp_path):
    judge, _ = make_judge(tmp_path=tmp_path)
    judge.judge(jpeg(BLACK), meta={"seq": "0", "reason": "boot"})
    judge.judge(jpeg(BLACK), meta={"seq": "1"})
    assert len(list((tmp_path / "ev").glob("*_wake.jpg"))) == 1


def test_judge_bad_jpeg():
    judge, _ = make_judge()
    with pytest.raises(ValueError):
        judge.judge(b"not a jpeg")


@pytest.fixture
def server():
    cfg = Config()
    cfg.spray.mode = "reply"
    cfg.server.host = "127.0.0.1"
    cfg.server.port = 0
    cfg.server.token = "tok"
    srv = serve(cfg, FrameJudge(cfg, ColorDetector()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def post(url, body, token="tok"):
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "image/jpeg", "X-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_frame_api(server):
    with urllib.request.urlopen(server + "/api/health", timeout=5) as r:
        assert json.loads(r.read())["ok"] is True
    codes = [post(server + f"/api/frame?device=garden&seq={i}", jpeg(RED)) for i in range(3)]
    assert codes[-1][0] == 200 and codes[-1][1]["spray"] is True


def test_http_rejects_bad_token(server):
    assert post(server + "/api/frame", jpeg(RED), token="nope")[0] == 401


def test_http_rejects_garbage(server):
    assert post(server + "/api/frame", b"xxx")[0] == 400
