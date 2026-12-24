"""動作確認用のサンプル画像を samples/ に用意する。

Ultralytics が GitHub で配っている coco128（COCO の先頭128枚）をダウンロードし、
猫が写った画像・猫と人が写った画像・どちらも写っていない画像をコピーします。
画像の著作権は各撮影者にあるので、リポジトリには入れません（samples/ は .gitignore 済み）。

  python tools/fetch_samples.py
  cat-detect check samples/cat --fps 1
"""

from __future__ import annotations

import io
import shutil
import urllib.request
import zipfile
from pathlib import Path

URL = "https://github.com/ultralytics/assets/releases/download/v0.0.0/coco128.zip"
CAT, PERSON = 15, 0


def main() -> None:
    out = Path("samples")
    print(f"ダウンロード中: {URL}")
    data = urllib.request.urlopen(URL, timeout=120).read()
    zf = zipfile.ZipFile(io.BytesIO(data))
    labels = {}
    for name in zf.namelist():
        if name.startswith("coco128/labels/") and name.endswith(".txt"):
            classes = {int(line.split()[0]) for line in zf.read(name).decode().splitlines() if line.strip()}
            labels[Path(name).stem] = classes
    groups = {
        "cat": [k for k, c in labels.items() if CAT in c and PERSON not in c],
        "cat_and_person": [k for k, c in labels.items() if CAT in c and PERSON in c],
        "no_cat": [k for k, c in labels.items() if CAT not in c and PERSON not in c][:5],
    }
    for group, stems in groups.items():
        d = out / group
        d.mkdir(parents=True, exist_ok=True)
        for s in stems:
            with zf.open(f"coco128/images/train2017/{s}.jpg") as src, open(d / f"{s}.jpg", "wb") as dst:
                shutil.copyfileobj(src, dst)
        print(f"{d}: {len(stems)} 枚")


if __name__ == "__main__":
    main()
