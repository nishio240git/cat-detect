"""入力 → 検出 → 判定 → 散水 をつなぐ本体ループ。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .config import Config
from .decision import Action, Result, SprayDecider
from .events import EventLog
from .types import Frame

log = logging.getLogger(__name__)


@dataclass
class Stats:
    frames: int = 0
    cat_frames: int = 0
    blocked_frames: int = 0
    sprays: int = 0
    failed_sprays: int = 0
    spray_times: list[float] = field(default_factory=list)


class Runner:
    def __init__(self, cfg: Config, source, detector, sprayer, events: EventLog | None = None):
        self.cfg = cfg
        self.source = source
        self.detector = detector
        self.sprayer = sprayer
        self.events = events
        self.decider = SprayDecider(cfg.decision)
        self.stats = Stats()
        self._last_action: Action | None = None

    def step(self, frame: Frame) -> Result:
        dets = self.detector.detect(frame.image)
        result = self.decider.update(dets, frame.t)
        s = self.stats
        s.frames += 1
        if result.cats:
            s.cat_frames += 1
        if result.action is Action.BLOCKED:
            s.blocked_frames += 1

        if result.action is Action.SPRAY:
            ok = self.sprayer.spray(self.cfg.spray.duration_ms)
            if ok:
                self.decider.record_spray(frame.t)
                s.sprays += 1
                s.spray_times.append(frame.t)
            else:
                s.failed_sprays += 1
            if self.events:
                self.events.record("spray" if ok else "spray_failed", result, frame.image, dets, {"t": round(frame.t, 2)})
        elif result.action is Action.BLOCKED and result.cats and self._last_action is not Action.BLOCKED:
            # 猫と人が一緒に写って見送った場面は、あとで確認できるように残す
            if self.events:
                self.events.record("blocked", result, frame.image, dets, {"t": round(frame.t, 2)})

        if result.action is not self._last_action:
            level = logging.INFO if result.action is not Action.IDLE else logging.DEBUG
            log.log(level, "[t=%.1f] %s: %s", frame.t, result.action.value, result.reason)
        self._last_action = result.action
        return result

    def run(self, max_frames: int | None = None, on_result=None) -> Stats:
        for frame in self.source.frames():
            result = self.step(frame)
            if on_result:
                on_result(frame, result)
            if max_frames is not None and self.stats.frames >= max_frames:
                break
        return self.stats
