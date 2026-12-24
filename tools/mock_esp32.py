"""ESP32 カメラの代わりをする小さな HTTP サーバー（実機なしで通しの動作を確かめる用）。

firmware/esp32_cam_always_on と同じ API を返します。
  GET  /capture  フォルダの画像を順に JPEG で返す（X-Motion ヘッダー付き）
  GET  /status   {"motion": ..., "pump_on": ...}
  POST /spray?ms=1500  散水したふりをしてログに出す（最長時間・最短間隔も実機と同じく強制）
  POST /stop

使い方:
  python tools/mock_esp32.py --images samples/ --port 8081
  # 別のターミナルで（config.yaml の source.url と spray.url を http://127.0.0.1:8081 にする）
  cat-detect run -c config.yaml
"""

from __future__ import annotations

import argparse
import itertools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2

MAX_SPRAY_MS = 5000
MIN_SPRAY_INTERVAL_MS = 10000
EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


class MockEsp32:
    def __init__(self, images: list[Path], token: str = "", motion: str = "always"):
        self.jpegs = []
        for p in images:
            img = cv2.imread(str(p))
            if img is None:
                continue
            ok, buf = cv2.imencode(".jpg", img)
            if ok:
                self.jpegs.append(buf.tobytes())
        if not self.jpegs:
            raise SystemExit("画像が1枚も読めませんでした")
        self.cycle = itertools.cycle(self.jpegs)
        self.token = token
        self.motion_mode = motion
        self.lock = threading.Lock()
        self.pump_until = 0.0
        self.last_spray = None
        self.sprays: list[dict] = []
        self.started = time.monotonic()

    def motion(self) -> bool:
        if self.motion_mode == "always":
            return True
        if self.motion_mode == "never":
            return False
        # "blink": 10秒ごとに5秒だけ反応
        return int(time.monotonic() - self.started) % 10 < 5

    def pump_on(self) -> bool:
        return time.monotonic() < self.pump_until

    def spray(self, ms: int) -> tuple[int, dict]:
        with self.lock:
            now = time.monotonic()
            if self.last_spray is not None and (now - self.last_spray) * 1000 < MIN_SPRAY_INTERVAL_MS:
                return 429, {"ok": False, "error": "too soon"}
            ms = max(1, min(ms, MAX_SPRAY_MS))
            self.last_spray = now
            self.pump_until = now + ms / 1000
            self.sprays.append({"time": time.strftime("%H:%M:%S"), "ms": ms})
            print(f"[mock-esp32] 散水 {ms} ms", flush=True)
            return 200, {"ok": True, "ms": ms}


def make_handler(dev: MockEsp32):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # 静かにする
            pass

        def _json(self, code: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            return not dev.token or self.headers.get("X-Token") == dev.token

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/capture":
                data = next(dev.cycle)
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Motion", "1" if dev.motion() else "0")
                self.end_headers()
                self.wfile.write(data)
            elif path == "/status":
                self._json(200, {"motion": dev.motion(), "pump_on": dev.pump_on(), "sprays": len(dev.sprays)})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            u = urlparse(self.path)
            if not self._authorized():
                self._json(401, {"ok": False, "error": "bad token"})
                return
            if u.path == "/spray":
                try:
                    ms = int(parse_qs(u.query).get("ms", ["1000"])[0])
                except ValueError:
                    self._json(400, {"ok": False, "error": "bad ms"})
                    return
                self._json(*dev.spray(ms))
            elif u.path == "/stop":
                dev.pump_until = 0.0
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

    return Handler


def serve(dev: MockEsp32, host: str = "127.0.0.1", port: int = 8081) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(dev))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", required=True, help="返す画像のフォルダ（または画像1枚）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--token", default="")
    ap.add_argument("--motion", choices=["always", "never", "blink"], default="always")
    a = ap.parse_args()
    p = Path(a.images)
    files = [p] if p.is_file() else sorted(f for f in p.iterdir() if f.suffix.lower() in EXTS)
    srv = serve(MockEsp32(files, a.token, a.motion), a.host, a.port)
    print(f"[mock-esp32] http://{a.host}:{a.port} で待ち受け中（画像 {len(files)} 枚）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
