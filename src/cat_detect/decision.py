"""撒くか撒かないかを決める部分。

カメラにもモデルにも依存しない純粋なロジックなので、テストで細かく確かめられます。
判定の順番:
  1. 人（block_labels）が写っていたら、その後 block_hold_sec 秒は撒かない
  2. 信頼度・大きさ・範囲（ROI）を満たす猫がいるフレームを数える
  3. 直近 window_frames 枚中 required_hits 枚以上で猫が見えたら「撒きたい」
  4. 時間帯・クールダウン・1時間の回数上限を満たしていれば SPRAY
"""

from __future__ import annotations

import datetime as dt
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

from .config import DecisionConfig
from .types import Detection


class Action(str, Enum):
    IDLE = "idle"  # 猫なし
    WATCHING = "watching"  # 猫は見えたが、まだ回数が足りない
    SPRAY = "spray"  # 撒く
    BLOCKED = "blocked"  # 人がいる（最近いた）ので撒かない
    COOLDOWN = "cooldown"  # 前回の散水から時間がたっていない
    RATE_LIMITED = "rate_limited"  # 1時間の上限に達した
    OUTSIDE_HOURS = "outside_hours"  # 撒かない時間帯


@dataclass
class Result:
    action: Action
    reason: str
    cats: list[Detection] = field(default_factory=list)
    blockers: list[Detection] = field(default_factory=list)
    hits: int = 0


class SprayDecider:
    def __init__(self, cfg: DecisionConfig):
        self.cfg = cfg
        self._history: deque[tuple[float, bool]] = deque(maxlen=cfg.window_frames)
        self._last_block_t: float | None = None
        self._last_spray_t: float | None = None
        self._spray_times: deque[float] = deque()

    # --- 検出結果のふるい分け -------------------------------------------------
    def _in_roi(self, det: Detection) -> bool:
        if self.cfg.roi is None:
            return True
        x1, y1, x2, y2 = self.cfg.roi
        cx, cy = det.center
        return x1 <= cx <= x2 and y1 <= cy <= y2

    def cats_in(self, dets: list[Detection]) -> list[Detection]:
        c = self.cfg
        return [
            d
            for d in dets
            if d.label in c.cat_labels and d.conf >= c.cat_conf and d.area >= c.min_cat_area and self._in_roi(d)
        ]

    def blockers_in(self, dets: list[Detection]) -> list[Detection]:
        # 人は ROI の外にいても撒かない（水が飛ぶ範囲は読めないので安全側）
        return [d for d in dets if d.label in self.cfg.block_labels and d.conf >= self.cfg.block_conf]

    def _in_active_hours(self, now: dt.datetime) -> bool:
        if self.cfg.active_hours is None:
            return True
        start, end = self.cfg.active_hours
        h = now.hour
        if start == end:
            return True
        if start < end:
            return start <= h < end
        return h >= start or h < end  # 日をまたぐ（例 [18, 7]）

    # --- 本体 ---------------------------------------------------------------
    def update(self, dets: list[Detection], t: float, wall: dt.datetime | None = None) -> Result:
        """1フレーム分の検出結果を入れて、どうするかを返す。

        SPRAY が返ったら、実際に撒けたときに record_spray(t) を呼ぶこと。
        """
        c = self.cfg
        wall = wall or dt.datetime.now()
        cats = self.cats_in(dets)
        blockers = self.blockers_in(dets)

        if blockers:
            self._last_block_t = t
            self._history.clear()
            labels = ",".join(sorted({b.label for b in blockers}))
            return Result(Action.BLOCKED, f"{labels} が写っている", cats, blockers)

        self._history.append((t, bool(cats)))
        hits = sum(1 for ht, hit in self._history if hit and t - ht <= c.window_sec)

        if not cats and hits == 0:
            return Result(Action.IDLE, "猫なし", cats, blockers, hits)

        if self._last_block_t is not None and t - self._last_block_t < c.block_hold_sec:
            left = c.block_hold_sec - (t - self._last_block_t)
            return Result(Action.BLOCKED, f"人を見てから {left:.0f} 秒は撒かない", cats, blockers, hits)

        if hits < c.required_hits:
            return Result(Action.WATCHING, f"猫 {hits}/{c.required_hits}", cats, blockers, hits)

        if not self._in_active_hours(wall):
            return Result(Action.OUTSIDE_HOURS, "撒かない時間帯", cats, blockers, hits)

        if self._last_spray_t is not None and t - self._last_spray_t < c.cooldown_sec:
            left = c.cooldown_sec - (t - self._last_spray_t)
            return Result(Action.COOLDOWN, f"クールダウン中（あと {left:.0f} 秒）", cats, blockers, hits)

        while self._spray_times and t - self._spray_times[0] >= 3600:
            self._spray_times.popleft()
        if len(self._spray_times) >= c.max_sprays_per_hour:
            return Result(Action.RATE_LIMITED, f"1時間の上限 {c.max_sprays_per_hour} 回に達した", cats, blockers, hits)

        return Result(Action.SPRAY, f"猫 {hits}/{c.required_hits}", cats, blockers, hits)

    def record_spray(self, t: float) -> None:
        """実際に撒いたことを記録する（クールダウンと回数上限の起点）。"""
        self._last_spray_t = t
        self._spray_times.append(t)
        self._history.clear()
