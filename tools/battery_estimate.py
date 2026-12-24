"""電池版 ESP32 の電池の持ちを見積もる。

実測した値を入れて使います（測り方は README の「電池の持ち」を参照）。

  python tools/battery_estimate.py --capacity 10000 --sleep-ma 5 --wake-ma 200 --wake-sec 5 --wakes 30
  python tools/battery_estimate.py --capacity 10000 --sleep-ma 5 --wake-mah 0.3 --events events/events.jsonl
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path


def wakes_per_day(events: Path) -> float:
    times = []
    for line in events.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("kind") == "wake":
            times.append(dt.datetime.fromisoformat(e["time"]))
    if len(times) < 2:
        raise SystemExit("events.jsonl に起きた記録（wake）が2件以上ありません")
    days = max((max(times) - min(times)).total_seconds() / 86400, 1 / 24)
    return len(times) / days


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--capacity", type=float, required=True, help="電池の容量 mAh（モバイルバッテリーの表示値）")
    ap.add_argument("--efficiency", type=float, default=0.65,
                    help="表示容量のうち 5V で実際に使える割合（3.7V→5V の変換ロス込み。既定 0.65）")
    ap.add_argument("--sleep-ma", type=float, required=True, help="スリープ中の電流 mA（5V側で測った値）")
    ap.add_argument("--wake-mah", type=float, help="1回起きるあたりの消費 mAh（USB電流計の積算値から）")
    ap.add_argument("--wake-ma", type=float, help="起きている間の平均電流 mA（--wake-mah の代わり）")
    ap.add_argument("--wake-sec", type=float, default=5.0, help="1回起きている秒数（シリアルの awake 表示）")
    ap.add_argument("--wakes", type=float, help="1日に起きる回数")
    ap.add_argument("--events", type=Path, help="serve の events.jsonl から1日の回数を数える")
    a = ap.parse_args()

    if a.wake_mah is None:
        if a.wake_ma is None:
            raise SystemExit("--wake-mah か --wake-ma のどちらかを指定してください")
        a.wake_mah = a.wake_ma * a.wake_sec / 3600
    wakes = wakes_per_day(a.events) if a.events else a.wakes
    if wakes is None:
        raise SystemExit("--wakes か --events のどちらかを指定してください")

    usable = a.capacity * a.efficiency
    sleep_day = a.sleep_ma * 24
    wake_day = a.wake_mah * wakes
    total = sleep_day + wake_day
    print(f"使える容量     : {usable:.0f} mAh")
    print(f"スリープで消費 : {sleep_day:.1f} mAh/日")
    print(f"起きて消費     : {wake_day:.1f} mAh/日（{wakes:.1f} 回 × {a.wake_mah:.3f} mAh）")
    print(f"見積もり       : 約 {usable / total:.0f} 日")


if __name__ == "__main__":
    main()
