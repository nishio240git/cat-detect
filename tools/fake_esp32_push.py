"""電池版 ESP32（firmware/esp32_cam_pir_push）の真似をして、画像を cat-detect serve に送る。

実機がなくても serve の動きを確かめられます。1回「起きた」ことにして、フォルダの画像を
1枚ずつ送り、返事が spray なら「散水」と表示し、continue が false なら止めます。

  cat-detect serve -c config.yaml            # 別のターミナルで
  python tools/fake_esp32_push.py samples/cat --server http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

EXTS = {".jpg", ".jpeg"}


def send(server: str, jpeg: bytes, seq: int, wake: int, device: str, token: str) -> dict:
    url = f"{server.rstrip('/')}/api/frame?device={device}&wake={wake}&seq={seq}&reason=pir"
    headers = {"Content-Type": "image/jpeg", "X-Motion": "1"}
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=jpeg, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", help="JPEG のフォルダ（または1枚）")
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--token", default="")
    ap.add_argument("--device", default="garden")
    ap.add_argument("--wake", type=int, default=1)
    ap.add_argument("--interval", type=float, default=0.3)
    ap.add_argument("--max-frames", type=int, default=8)
    a = ap.parse_args()
    p = Path(a.images)
    files = [p] if p.is_file() else sorted(f for f in p.iterdir() if f.suffix.lower() in EXTS)
    for seq in range(min(a.max_frames, max(len(files), 1) * 3)):
        f = files[seq % len(files)]
        try:
            r = send(a.server, f.read_bytes(), seq, a.wake, a.device, a.token)
        except urllib.error.URLError as e:
            raise SystemExit(f"送れませんでした: {e}")
        print(f"seq={seq} {f.name}: {r['action']} ({r['reason']})")
        if r.get("spray"):
            print(f"  → ここで {r['spray_ms']} ミリ秒散水")
        if not r.get("continue", True):
            break
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
