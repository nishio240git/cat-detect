"""散水の合図を出す部分。

- DryRunSprayer: 撒かずにログに出すだけ（既定。誤検知の具合を見てから本番にする）
- HttpSprayer  : ESP32 の POST /spray?ms=... を呼ぶ。ESP32 側でも最長時間と最短間隔を
                 強制しているので、PC 側が暴走しても撒きっぱなしにはならない
- ReplySprayer : 電池式（serve）用。画像への返事で撒かせる
"""

from __future__ import annotations

import logging

import requests

from .config import SprayConfig

log = logging.getLogger(__name__)


class DryRunSprayer:
    def __init__(self):
        self.count = 0

    def spray(self, duration_ms: int) -> bool:
        self.count += 1
        log.info("【dry_run】ここで %d ミリ秒散水します（実際には撒いていません）", duration_ms)
        return True


class HttpSprayer:
    def __init__(self, cfg: SprayConfig, session: requests.Session | None = None):
        self.cfg = cfg
        self.base = cfg.url.rstrip("/")
        self.http = session or requests.Session()

    def _headers(self) -> dict:
        return {"X-Token": self.cfg.token} if self.cfg.token else {}

    def spray(self, duration_ms: int) -> bool:
        try:
            r = self.http.post(
                f"{self.base}/spray",
                params={"ms": int(duration_ms)},
                headers=self._headers(),
                timeout=self.cfg.timeout_sec,
            )
        except requests.RequestException as e:
            log.error("散水の合図を送れませんでした: %s", e)
            return False
        if r.status_code == 200:
            log.info("散水しました（%d ミリ秒）", duration_ms)
            return True
        if r.status_code == 429:
            log.warning("ESP32 側の最短間隔に引っかかり、撒きませんでした")
        elif r.status_code == 401:
            log.error("ESP32 にトークンを拒否されました。spray.token と secrets.h の API_TOKEN を合わせてください")
        else:
            log.error("散水の合図が失敗しました: HTTP %d %s", r.status_code, r.text[:200])
        return False

    def stop(self) -> bool:
        try:
            r = self.http.post(f"{self.base}/stop", headers=self._headers(), timeout=self.cfg.timeout_sec)
            return r.status_code == 200
        except requests.RequestException:
            return False


class ReplySprayer:
    """serve 用。実際に撒くのは ESP32 で、ここでは「撒いて」と返事することを記録するだけ。"""

    def __init__(self):
        self.count = 0

    def spray(self, duration_ms: int) -> bool:
        self.count += 1
        log.info("ESP32 に %d ミリ秒の散水を指示します", duration_ms)
        return True


def make_sprayer(cfg: SprayConfig):
    if cfg.mode == "dry_run":
        return DryRunSprayer()
    if cfg.mode == "http":
        return HttpSprayer(cfg)
    if cfg.mode == "reply":
        raise ValueError("spray.mode: reply は serve コマンド用です。run では http か dry_run を使ってください")
    raise ValueError(f"spray.mode が不正です: {cfg.mode}")
