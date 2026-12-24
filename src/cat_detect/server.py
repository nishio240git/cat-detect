"""電池式 ESP32 から画像を受け取って、その場で判定を返す HTTP サーバー（serve コマンド）。

ESP32（firmware/esp32_cam_pir_push）は普段はスリープしていて、人感センサーが反応すると起き、
数枚撮って1枚ずつここへ送ってきます。

  POST /api/frame?device=garden&wake=12&seq=0&reason=pir
       本文: JPEG（Content-Type: image/jpeg）、ヘッダー X-Token（設定したとき）
  → 200 {"action":"watching","spray":false,"spray_ms":0,"continue":true,"reason":"猫 1/3"}

  spray が true なら ESP32 はその場で spray_ms ミリ秒ポンプを回す。
  continue が false なら、それ以上撮らずにスリープしてよい（撒いた・人がいた・クールダウン中など）。

  GET /api/health → {"ok": true}（接続確認用）

判定の状態（連続フレームの数、クールダウンなど）は device ごとに持ちます。
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from .app import Runner
from .config import Config
from .decision import Action, Result
from .events import EventLog
from .sprayer import DryRunSprayer, ReplySprayer
from .types import Frame

log = logging.getLogger(__name__)

# この結果なら、もう撮り続けなくてよい
_STOP_ACTIONS = {Action.SPRAY, Action.BLOCKED, Action.COOLDOWN, Action.RATE_LIMITED, Action.OUTSIDE_HOURS}


class FrameJudge:
    """受け取った画像を判定する部分（HTTP から切り離してテストしやすくしている）。"""

    def __init__(self, cfg: Config, detector, events: EventLog | None = None, clock=time.monotonic):
        self.cfg = cfg
        self.detector = detector
        self.events = events
        self.clock = clock
        self.instruct = cfg.spray.mode != "dry_run"
        self._runners: dict[str, Runner] = {}
        self._lock = threading.Lock()  # モデルは1つなので1枚ずつ処理する

    def _runner(self, device: str) -> Runner:
        if device not in self._runners:
            sprayer = ReplySprayer() if self.instruct else DryRunSprayer()
            self._runners[device] = Runner(self.cfg, None, self.detector, sprayer, self.events)
        return self._runners[device]

    def judge(self, jpeg: bytes, device: str = "esp32", meta: dict | None = None) -> dict:
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("JPEG を読めません")
        meta = meta or {}
        with self._lock:
            frame = Frame(img, self.clock(), meta={"source": "push", "device": device, **meta})
            if self.events and self.cfg.events.save_wake_frames and str(meta.get("seq")) == "0":
                self.events.record("wake", Result(Action.IDLE, str(meta.get("reason", ""))), img, [], {"device": device, **meta})
            result = self._runner(device).step(frame)
        spray = result.action is Action.SPRAY and self.instruct
        return {
            "action": result.action.value,
            "spray": spray,
            "spray_ms": self.cfg.spray.duration_ms if spray else 0,
            "continue": result.action not in _STOP_ACTIONS,
            "reason": result.reason,
            "detections": [{"label": d.label, "conf": round(d.conf, 3)} for d in result.cats + result.blockers],
        }


def make_handler(judge: FrameJudge, cfg: Config):
    token = cfg.server.token
    max_body = cfg.server.max_body_bytes

    class Handler(BaseHTTPRequestHandler):
        server_version = "cat-detect"

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        def _json(self, code: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            return not token or hmac.compare_digest(self.headers.get("X-Token", ""), token)

        def do_GET(self):
            if urlparse(self.path).path == "/api/health":
                self._json(200, {"ok": True, "dry_run": not judge.instruct})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path != "/api/frame":
                self._json(404, {"error": "not found"})
                return
            if not self._authorized():
                self._json(401, {"error": "bad token"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > max_body:
                self._json(413 if length > max_body else 400, {"error": "bad length"})
                return
            body = self.rfile.read(length)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            device = q.pop("device", "esp32")[:32]
            if self.headers.get("X-Motion") is not None:
                q["motion"] = self.headers.get("X-Motion")
            try:
                resp = judge.judge(body, device, q)
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, resp)

    return Handler


def serve(cfg: Config, judge: FrameJudge) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((cfg.server.host, cfg.server.port), make_handler(judge, cfg))
