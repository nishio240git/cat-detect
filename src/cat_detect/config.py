"""設定ファイル（YAML）の読み込み。

パスワードなどの秘密情報は設定ファイルに直接書かず、${ENV_NAME} の形で環境変数から読めます。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class SourceConfig:
    # esp32: ESP32カメラの /capture を取りに行く
    # rtsp : Tapo などの RTSP カメラ
    # video: 動画ファイル・USBカメラ番号・その他 OpenCV で開ける URL
    # images: 画像フォルダ（動作確認用）
    type: str = "esp32"
    # esp32 のとき: ESP32 のアドレス（例 http://192.168.1.50）
    url: str = "http://192.168.1.50"
    # rtsp のとき
    rtsp_host: str = ""
    rtsp_port: int = 554
    rtsp_path: str = "stream2"  # Tapo: stream1=高画質, stream2=低画質
    rtsp_user: str = ""
    rtsp_password: str = ""
    rtsp_url: str = ""  # URL を丸ごと指定したいとき（指定すると上の項目より優先）
    # video / images のとき
    path: str = ""
    loop: bool = False
    # 共通: 1秒あたり何枚を判定にかけるか
    fps: float = 3.0
    timeout_sec: float = 5.0
    reconnect_sec: float = 5.0
    # esp32: PIR が反応している間（と、その後 motion_hold_sec 秒）だけ撮る
    use_pir: bool = True
    motion_hold_sec: float = 10.0
    status_poll_sec: float = 0.3


@dataclass
class DetectorConfig:
    # yolo: Ultralytics YOLO（既定） / none: 検知しない（配線確認用）
    type: str = "yolo"
    model: str = "yolo11n.pt"
    device: str = "cpu"  # NVIDIA GPU があれば "0"
    imgsz: int = 640
    # モデルに渡す下限。判定用のしきい値は decision 側で決める
    min_conf: float = 0.25


@dataclass
class DecisionConfig:
    cat_labels: list[str] = field(default_factory=lambda: ["cat"])
    # これが写っていたら撒かない
    block_labels: list[str] = field(default_factory=lambda: ["person"])
    cat_conf: float = 0.5
    block_conf: float = 0.35
    # 画面に占める猫の枠の面積の下限（0〜1）。遠くの小さな誤検知を落とす
    min_cat_area: float = 0.002
    # 猫の枠の中心がこの範囲にあるときだけ数える [x1, y1, x2, y2]（0〜1）。null なら画面全体
    roi: list[float] | None = None
    # 直近 window_frames 枚のうち required_hits 枚以上で猫が見えたら散水
    window_frames: int = 4
    required_hits: int = 3
    # ただし window_sec 秒より古い判定は数えない
    window_sec: float = 5.0
    # 人を見たら、その後この秒数は撒かない
    block_hold_sec: float = 30.0
    # 散水してから次に撒けるまでの秒数
    cooldown_sec: float = 60.0
    # 1時間あたりの散水回数の上限（タンクの水がなくなるのを防ぐ）
    max_sprays_per_hour: int = 6
    # 撒いてよい時間帯 [開始時, 終了時]（0〜24、日をまたいでもよい）。null なら終日
    active_hours: list[int] | None = None


@dataclass
class SprayConfig:
    # dry_run: 撒かずにログだけ（既定）
    # http   : run のとき。PC から ESP32 の POST /spray を呼ぶ（常時給電のファームウェア用）
    # reply  : serve のとき。ESP32 から届いた画像への返事で「撒いて」と伝える（電池式のファームウェア用）
    mode: str = "dry_run"
    url: str = "http://192.168.1.50"
    duration_ms: int = 1500
    token: str = ""
    timeout_sec: float = 3.0


@dataclass
class EventConfig:
    save_dir: str = "events"
    # 散水した瞬間と、人がいて見送った瞬間の画像を枠つきで保存する
    save_images: bool = True
    # serve のとき、ESP32 が起きるたびに最初の1枚を保存する（カメラの向き・ROI の確認用）
    save_wake_frames: bool = True


@dataclass
class ServerConfig:
    """serve コマンド（電池式 ESP32 から画像を受け取る）の設定。"""

    host: str = "0.0.0.0"
    port: int = 8000
    # ESP32 の secrets.h の API_TOKEN と同じ値。空ならトークン確認をしない
    token: str = ""
    max_body_bytes: int = 2_000_000


@dataclass
class Config:
    source: SourceConfig = field(default_factory=SourceConfig)
    detector: DetectorConfig = field(default_factory=DetectorConfig)
    decision: DecisionConfig = field(default_factory=DecisionConfig)
    spray: SprayConfig = field(default_factory=SprayConfig)
    events: EventConfig = field(default_factory=EventConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    log_level: str = "INFO"


_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(value: Any) -> Any:
    """文字列中の ${NAME} や ${NAME:-既定値} を環境変数で置き換える。"""
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_env(v) for k, v in value.items()}
    return value


def _build(cls, data: dict | None, where: str):
    obj = cls()
    if not data:
        return obj
    if not isinstance(data, dict):
        raise ValueError(f"{where}: 項目の並び（辞書）である必要があります")
    known = {f.name: f for f in fields(cls)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"{where}.{key}: 知らない設定項目です")
        current = getattr(obj, key)
        if is_dataclass(current):
            value = _build(type(current), value, f"{where}.{key}")
        setattr(obj, key, value)
    return obj


def validate(cfg: Config) -> None:
    d = cfg.decision
    if d.required_hits < 1 or d.required_hits > d.window_frames:
        raise ValueError("decision.required_hits は 1 以上 window_frames 以下にしてください")
    if d.roi is not None and (len(d.roi) != 4 or not (d.roi[0] < d.roi[2] and d.roi[1] < d.roi[3])):
        raise ValueError("decision.roi は [x1, y1, x2, y2]（x1<x2, y1<y2）で指定してください")
    if d.active_hours is not None and len(d.active_hours) != 2:
        raise ValueError("decision.active_hours は [開始時, 終了時] で指定してください")
    if cfg.source.type not in ("esp32", "rtsp", "video", "images"):
        raise ValueError(f"source.type が不正です: {cfg.source.type}")
    if cfg.spray.mode not in ("dry_run", "http", "reply"):
        raise ValueError(f"spray.mode が不正です: {cfg.spray.mode}")
    if cfg.source.fps <= 0:
        raise ValueError("source.fps は 0 より大きくしてください")


def load_config(path: str | Path | None) -> Config:
    """YAML を読み込んで Config を返す。path が None なら既定値。"""
    data: dict = {}
    if path is not None:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    cfg = _build(Config, expand_env(data), "config")
    validate(cfg)
    return cfg
