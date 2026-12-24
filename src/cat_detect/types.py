"""モジュール間で受け渡すデータ型。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Detection:
    """検出結果1件。box は画像サイズで割った 0〜1 の座標 (x1, y1, x2, y2)。"""

    label: str
    conf: float
    box: tuple[float, float, float, float]

    @property
    def area(self) -> float:
        x1, y1, x2, y2 = self.box
        return max(0.0, x2 - x1) * max(0.0, y2 - y1)

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.box
        return ((x1 + x2) / 2, (y1 + y2) / 2)


@dataclass
class Frame:
    """カメラなどから取り出した1枚の画像。

    t は秒単位の時刻。実機では time.monotonic()、動画ファイルでは動画内の再生位置。
    判定ロジックはこの t だけを使うので、動画を実時間より速く流してもクールダウン等が正しく効く。
    motion は PIR センサーの状態（分からないときは None）。
    """

    image: np.ndarray
    t: float
    motion: bool | None = None
    meta: dict = field(default_factory=dict)
