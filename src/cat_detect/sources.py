"""映像の入力元。どれも frames() で Frame を順に返します。

- Esp32Source : ESP32カメラの /status（PIR）と /capture（JPEG）を HTTP で取りに行く
- RtspSource  : Tapo などの RTSP カメラ。切れたら自動でつなぎ直す
- VideoSource : 動画ファイルや USB カメラ（動作確認用）。時刻は動画内の再生位置
- ImageDirSource : 画像フォルダ（動作確認用）
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np
import requests

from .config import SourceConfig
from .types import Frame

log = logging.getLogger(__name__)

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


class Esp32Source:
    """firmware/esp32_cam_always_on を書き込んだ常時給電の ESP32 から画像を取る。

    use_pir が有効なら、PIR が反応している間とその後 motion_hold_sec 秒だけ撮る。
    PC の負荷と、何もいないときの誤検知を減らすため。
    """

    def __init__(self, cfg: SourceConfig, session: requests.Session | None = None, sleep=time.sleep, clock=time.monotonic):
        self.cfg = cfg
        self.base = cfg.url.rstrip("/")
        self.http = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last_motion_t: float | None = None

    def motion(self) -> bool:
        r = self.http.get(f"{self.base}/status", timeout=self.cfg.timeout_sec)
        r.raise_for_status()
        return bool(r.json().get("motion"))

    def capture(self) -> Frame | None:
        r = self.http.get(f"{self.base}/capture", timeout=self.cfg.timeout_sec)
        r.raise_for_status()
        img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            log.warning("ESP32 から受け取った画像を読めませんでした（%d バイト）", len(r.content))
            return None
        m = r.headers.get("X-Motion")
        return Frame(img, self.clock(), motion=None if m is None else m == "1", meta={"source": "esp32"})

    def _armed(self) -> bool:
        if not self.cfg.use_pir:
            return True
        now = self.clock()
        if self.motion():
            self._last_motion_t = now
            return True
        return self._last_motion_t is not None and now - self._last_motion_t < self.cfg.motion_hold_sec

    def frames(self) -> Iterator[Frame]:
        interval = 1.0 / self.cfg.fps
        while True:
            try:
                if not self._armed():
                    self.sleep(self.cfg.status_poll_sec)
                    continue
                started = self.clock()
                frame = self.capture()
                if frame is not None:
                    yield frame
                self.sleep(max(0.0, interval - (self.clock() - started)))
            except requests.RequestException as e:
                log.warning("ESP32 (%s) に接続できません: %s。%.0f 秒後に再試行", self.base, e, self.cfg.reconnect_sec)
                self.sleep(self.cfg.reconnect_sec)


def build_rtsp_url(cfg: SourceConfig) -> str:
    """設定から RTSP の URL を作る。ユーザー名・パスワードは URL 用にエスケープする。"""
    if cfg.rtsp_url:
        return cfg.rtsp_url
    if not cfg.rtsp_host:
        raise ValueError("source.rtsp_host（カメラの IP アドレス）を設定してください")
    auth = ""
    if cfg.rtsp_user:
        auth = quote(cfg.rtsp_user, safe="")
        if cfg.rtsp_password:
            auth += ":" + quote(cfg.rtsp_password, safe="")
        auth += "@"
    path = cfg.rtsp_path.lstrip("/")
    return f"rtsp://{auth}{cfg.rtsp_host}:{cfg.rtsp_port}/{path}"


def redact_url(url: str) -> str:
    """ログに出すときにパスワードを伏せる。"""
    if "@" not in url or "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"


class RtspSource:
    """RTSP カメラ（Tapo C シリーズなど）から映像を受け取る。

    RTSP は届いたフレームを順にためるので、判定が追いつかないと映像が遅れていく。
    そこで裏で読み続けずに、毎回 grab() で溜まったフレームを捨ててから最新を取る。
    """

    def __init__(self, cfg: SourceConfig, opener=None, sleep=time.sleep, clock=time.monotonic):
        self.cfg = cfg
        self.url = build_rtsp_url(cfg)
        self.opener = opener or self._open
        self.sleep = sleep
        self.clock = clock

    def _open(self, url: str):
        # TCP の方が Wi-Fi 越しでも映像が崩れにくい
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def frames(self) -> Iterator[Frame]:
        interval = 1.0 / self.cfg.fps
        safe_url = redact_url(self.url)
        while True:
            cap = self.opener(self.url)
            if not cap.isOpened():
                log.warning("RTSP (%s) を開けません。%.0f 秒後に再試行", safe_url, self.cfg.reconnect_sec)
                cap.release()
                self.sleep(self.cfg.reconnect_sec)
                continue
            log.info("RTSP (%s) に接続しました", safe_url)
            last = self.clock() - interval
            while True:
                if not cap.grab():
                    log.warning("RTSP の映像が途切れました。つなぎ直します")
                    break
                now = self.clock()
                if now - last < interval:
                    continue  # 間引く（retrieve を飛ばすぶん軽い）
                ok, img = cap.retrieve()
                if not ok or img is None:
                    continue
                last = now
                yield Frame(img, now, meta={"source": "rtsp"})
            cap.release()
            self.sleep(self.cfg.reconnect_sec)


class VideoSource:
    """動画ファイル・USB カメラ番号・OpenCV で開ける URL。

    ファイルのときは実時間を待たずに fps 間隔で間引いて流し、時刻は動画の再生位置を使う。
    """

    def __init__(self, cfg: SourceConfig):
        self.cfg = cfg

    def frames(self) -> Iterator[Frame]:
        target = int(self.cfg.path) if self.cfg.path.isdigit() else self.cfg.path
        is_file = isinstance(target, str) and Path(target).exists()
        while True:
            cap = cv2.VideoCapture(target)
            if not cap.isOpened():
                raise RuntimeError(f"映像を開けません: {self.cfg.path}")
            video_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            step = max(1, round(video_fps / self.cfg.fps)) if is_file else 1
            idx = 0
            start = time.monotonic()
            while True:
                ok, img = cap.read()
                if not ok:
                    break
                if idx % step == 0:
                    t = idx / video_fps if is_file else time.monotonic() - start
                    yield Frame(img, t, meta={"source": "video", "index": idx})
                idx += 1
            cap.release()
            if not (is_file and self.cfg.loop):
                return


class ImageDirSource:
    """フォルダ内の画像を名前順に、fps 間隔で撮ったものとして流す。"""

    def __init__(self, cfg: SourceConfig):
        self.cfg = cfg

    def frames(self) -> Iterator[Frame]:
        p = Path(self.cfg.path)
        files = [p] if p.is_file() else sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS)
        if not files:
            raise RuntimeError(f"画像が見つかりません: {self.cfg.path}")
        i = 0
        while True:
            for f in files:
                img = cv2.imread(str(f))
                if img is None:
                    log.warning("画像を読めません: %s", f)
                    continue
                yield Frame(img, i / self.cfg.fps, meta={"source": "images", "file": f.name})
                i += 1
            if not self.cfg.loop:
                return


def make_source(cfg: SourceConfig):
    if cfg.type == "esp32":
        return Esp32Source(cfg)
    if cfg.type == "rtsp":
        return RtspSource(cfg)
    if cfg.type == "video":
        return VideoSource(cfg)
    if cfg.type == "images":
        return ImageDirSource(cfg)
    raise ValueError(f"source.type が不正です: {cfg.type}")
