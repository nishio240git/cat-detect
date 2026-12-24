"""コマンドライン。

  cat-detect serve --config config.yaml      電池式 ESP32 から画像を受け取って判定を返す
  cat-detect run --config config.yaml        カメラ（常時給電の ESP32・RTSP）を見続ける
  cat-detect check 動画や画像のパス            ファイルで検知と判定を試す（散水はしない）
  cat-detect spray-test --config config.yaml  ESP32 に1回だけ散水の合図を送る
  cat-detect snapshot --config config.yaml    カメラから1枚撮って保存（向きや ROI の確認用）
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import cv2

from .app import Runner
from .config import load_config
from .decision import Action
from .detector import make_detector
from .events import EventLog, draw
from .sources import IMAGE_EXTS, make_source
from .sprayer import DryRunSprayer, HttpSprayer, make_sprayer


def _setup_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _labels(cfg) -> list[str]:
    return list(dict.fromkeys(cfg.decision.cat_labels + cfg.decision.block_labels))


def cmd_run(args) -> int:
    cfg = load_config(args.config)
    _setup_logging(cfg.log_level)
    log = logging.getLogger("cat_detect")
    if cfg.spray.mode == "dry_run":
        log.info("spray.mode が dry_run なので、実際には撒きません")
    runner = Runner(
        cfg,
        make_source(cfg.source),
        make_detector(cfg.detector, _labels(cfg)),
        make_sprayer(cfg.spray),
        EventLog(cfg.events.save_dir, cfg.events.save_images, cfg.decision.roi),
    )
    try:
        runner.run()
    except KeyboardInterrupt:
        pass
    s = runner.stats
    log.info("終了: %d フレーム、猫 %d、散水 %d 回", s.frames, s.cat_frames, s.sprays)
    return 0


def cmd_serve(args) -> int:
    from .server import FrameJudge, serve

    cfg = load_config(args.config)
    _setup_logging(cfg.log_level)
    log = logging.getLogger("cat_detect")
    if cfg.spray.mode == "http":
        cfg.spray.mode = "reply"  # serve では返事で撒かせる
    if cfg.spray.mode == "dry_run":
        log.info("spray.mode が dry_run なので、ESP32 に撒く指示は出しません")
    if not cfg.server.token:
        log.warning("server.token が空です。家の LAN 内なら動きますが、設定をおすすめします")
    judge = FrameJudge(
        cfg,
        make_detector(cfg.detector, _labels(cfg)),
        EventLog(cfg.events.save_dir, cfg.events.save_images, cfg.decision.roi),
    )
    srv = serve(cfg, judge)
    log.info("http://%s:%d で ESP32 からの画像を待っています", cfg.server.host, cfg.server.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_check(args) -> int:
    cfg = load_config(args.config)
    _setup_logging("WARNING" if not args.verbose else "INFO")
    p = Path(args.path)
    cfg.source.path = str(p)
    cfg.source.loop = False
    if args.fps:
        cfg.source.fps = args.fps
    cfg.source.type = "images" if (p.is_dir() or p.suffix.lower() in IMAGE_EXTS) else "video"
    save_dir = Path(args.save_dir) if args.save_dir else None
    if save_dir:
        save_dir.mkdir(parents=True, exist_ok=True)

    detector = make_detector(cfg.detector, _labels(cfg))
    runner = Runner(cfg, make_source(cfg.source), detector, DryRunSprayer())

    def show(frame, result):
        name = frame.meta.get("file") or f"frame{frame.meta.get('index', runner.stats.frames)}"
        dets = result.cats + result.blockers
        found = ", ".join(f"{d.label}:{d.conf:.2f}" for d in dets) or "-"
        mark = " ★散水" if result.action is Action.SPRAY else ""
        print(f"t={frame.t:7.2f}s {name:>24}  {result.action.value:<13} {found}{mark}")
        if save_dir:
            cv2.imwrite(str(save_dir / f"{Path(name).stem}_{result.action.value}.jpg"), draw(frame.image, dets, cfg.decision.roi))

    s = runner.run(on_result=show)
    print(f"\n{s.frames} フレーム中、猫 {s.cat_frames}、人などで見送り {s.blocked_frames}、散水 {s.sprays} 回")
    if s.spray_times:
        print("散水した時刻: " + ", ".join(f"{t:.1f}s" for t in s.spray_times))
    return 0


def cmd_spray_test(args) -> int:
    cfg = load_config(args.config)
    _setup_logging(cfg.log_level)
    sprayer = HttpSprayer(cfg.spray)
    ms = args.ms or cfg.spray.duration_ms
    print(f"{cfg.spray.url} に {ms} ミリ秒の散水を送ります")
    return 0 if sprayer.spray(ms) else 1


def cmd_snapshot(args) -> int:
    cfg = load_config(args.config)
    _setup_logging(cfg.log_level)
    cfg.source.use_pir = False
    frame = next(iter(make_source(cfg.source).frames()))
    out = Path(args.out)
    roi = cfg.decision.roi
    cv2.imwrite(str(out), draw(frame.image, [], roi) if roi else frame.image)
    h, w = frame.image.shape[:2]
    print(f"{out} に保存しました（{w}x{h}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cat-detect", description="庭の猫を見つけて散水の合図を出す")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("serve", help="電池式 ESP32 から画像を受け取って判定を返す")
    p.add_argument("--config", "-c", default="config.yaml")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("run", help="カメラ（常時給電の ESP32・RTSP）を見続ける")
    p.add_argument("--config", "-c", default="config.yaml")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("check", help="動画・画像ファイルで検知と判定を試す（散水はしない）")
    p.add_argument("path", help="動画ファイル、画像ファイル、または画像フォルダ")
    p.add_argument("--config", "-c", default=None, help="判定のしきい値などを読む設定ファイル（省略時は既定値）")
    p.add_argument("--fps", type=float, default=None, help="1秒あたり何枚判定するか（既定は設定の source.fps）")
    p.add_argument("--save-dir", default=None, help="枠を描いた画像を保存するフォルダ")
    p.add_argument("--verbose", "-v", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("spray-test", help="ESP32 に1回だけ散水の合図を送る")
    p.add_argument("--config", "-c", default="config.yaml")
    p.add_argument("--ms", type=int, default=None)
    p.set_defaults(func=cmd_spray_test)

    p = sub.add_parser("snapshot", help="カメラから1枚撮って保存する")
    p.add_argument("--config", "-c", default="config.yaml")
    p.add_argument("--out", default="snapshot.jpg")
    p.set_defaults(func=cmd_snapshot)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
