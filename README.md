# cat-detect

庭（砂利の部分）に来た猫をカメラで見つけて、水をかける装置に合図を出すプログラムです。

ESP32 カメラは**電池で動かす前提**で、普段はスリープし、人感センサー（AM312）が反応したときだけ起きて写真を家の PC に送ります。PC が猫だと判断したら「撒いて」と返事をし、ESP32 がその場でポンプを回します。

```
  ┌─────────── 庭（電池） ───────────┐                ┌──── 家の PC ────┐
  │ AM312 が反応 → ESP32 が起きる      │  POST 画像     │ cat-detect serve │
  │ 撮影 ──────────────────────────────┼──────────────→ │ YOLO で猫・人検出 │
  │ 返事が spray → ポンプ（12V電池）   │ ←──────────────┼ 撒くか判定       │
  │ 落ち着いたら またスリープ          │  {"spray":true}│                  │
  └────────────────────────────────────┘                └──────────────────┘

  別の使い方: Tapo などの RTSP カメラを常時見張る（cat-detect run）
```

- **PC 側（`src/cat_detect/`）**: 画像を受け取り、YOLO で猫と人を検出し、撒くかどうかを決める
- **ESP32 側（`firmware/`）**
  - `esp32_cam_pir_push/` … **電池版（おすすめ）**。人感センサーで起きて画像を送る
  - `esp32_cam_always_on/` … 常時給電版。ずっと起きていて、PC が画像を取りに行く
- **実機なしで試す道具（`tools/`）**: ESP32 の真似をするスクリプト、サンプル画像の取得、電池の持ちの計算

最初は `spray.mode: dry_run`（撒かずにログだけ）になっています。誤検知の具合を見てから本番にしてください。

---

## 目次

1. [仕組みと、そう決めた理由](#1-仕組みとそう決めた理由)
2. [PC 側の準備](#2-pc-側の準備)
3. [実機なしで試す](#3-実機なしで試す)
4. [ESP32 カメラに書き込む](#4-esp32-カメラに書き込む)
5. [配線メモ（PIR・ポンプ・電池）](#5-配線メモpirポンプ電池)
6. [電池の持ち](#6-電池の持ち)
7. [Tapo などの RTSP カメラを使う](#7-tapo-などの-rtsp-カメラを使う)
8. [本番で動かす](#8-本番で動かす)
9. [設定の調整](#9-設定の調整)
10. [未確認のこと](#10-未確認のこと)

---

## 1. 仕組みと、そう決めた理由

### 判定の流れ

1枚ごとに次の順で決めます（`src/cat_detect/decision.py`）。

1. **人が写っていたら撒かない**。その後 `block_hold_sec`（既定30秒）も撒かない。人は ROI の外にいても止めます（水がどこまで飛ぶか読めないので安全側）
2. **猫を数える**。信頼度 `cat_conf`（0.5）以上、大きさ `min_cat_area`（画面の0.2%）以上、枠の中心が `roi` の中、の3つを満たすものだけ
3. **続けて見えたか確かめる**。直近 `window_frames`（4）枚のうち `required_hits`（3）枚以上で猫が見えたら「撒きたい」。1枚だけの誤検知では撒きません
4. **撒いてよいか確かめる**。時間帯 `active_hours`、前回から `cooldown_sec`（60秒）、1時間の上限 `max_sprays_per_hour`（6回）

撒いた瞬間と「猫と人が一緒に写って見送った」瞬間は、枠を描いた画像と `events/events.jsonl` に残るので、あとで誤検知を見直せます。電池版では、ESP32 が起きるたびに最初の1枚も残します（カメラの向きの確認用）。

### 電池版の通信: ESP32 が起きて PC に送る

- 常に映像を流すと ESP32 は約1Wを使い、モバイルバッテリーが1日ほどしか持ちません。そこで**普段はディープスリープ**にして、**AM312 が反応したときだけ起きます**
- 起きたら Wi-Fi につなぎ、1枚撮るごとに PC の `POST /api/frame` に送ります。PC は1枚ごとに判定して、`{"spray": true/false, "continue": true/false}` を返します
  - `spray: true` → ESP32 がその場でポンプを回す
  - `continue: false` → 撒いた・人がいた・クールダウン中など、もう撮らなくてよいのでスリープへ
- 1回起きたら最大8枚（約0.3秒おき）、最長20秒。動きが3秒止まったら早めに寝ます
- **起きてから最初の1枚を送るまでの遅れを縮める工夫**: Wi-Fi の接続を始めてからその間にカメラを起動する、前回つないだアクセスポイントとチャンネルを覚えておいてスキャンを省く、固定 IP にして DHCP を待たない（設定は任意）。それでも1〜3秒ほどはかかる見込みなので、猫が通り過ぎるだけだと間に合わないことがあります。フンをする猫はしばらく留まるので、そこで捕まえる考えです
- **ESP32 側でも安全を守ります**: 1回最長5秒、1回起きるごとに最大1回、前回から10秒たたないと回さない（スリープをまたいでも数える）、スリープ中はポンプのピンを LOW に固定

### 検知モデル: Ultralytics YOLO11n

- COCO で学習済みのモデルに **cat（猫）と person（人）がもともと入っている**ので、追加学習なしで使えます
- n（nano）は一番小さい版で、**CPU でも 640px 1枚 60〜150ms 程度**（この開発環境の CPU で計測）。常時起動の PC で十分回ります。NVIDIA GPU があれば `device: "0"` でさらに速くなります
- 夜の赤外線映像や、猫が小さく写る場合に見逃しが多ければ、`model: yolo11s.pt` など大きい版に変えるのが手軽です
- Ultralytics は AGPL-3.0 ライセンスです。自宅で使う分には問題ありませんが、このコードを公開・配布するときは注意してください

### 時刻の扱い

判定は「その画像の時刻」だけで動くので、動画ファイルを実時間より速く流しても、クールダウンなどが本番と同じように効きます。動画で設定を詰めてから実機に移せます。

---

## 2. PC 側の準備

Python 3.10 以上。Windows でも Ubuntu でも動くはずです（確認したのは Linux のみ）。

```bash
git clone https://github.com/nishio240git/cat-detect
cd cat-detect
python -m venv .venv
# Windows: .venv\Scripts\activate   / Linux・Mac: source .venv/bin/activate
pip install -e ".[yolo,dev]"
cp config.example.yaml config.yaml   # Windows: copy config.example.yaml config.yaml
```

初回の実行時に YOLO の重み（`yolo11n.pt`、約5MB）が自動でダウンロードされます。

テスト:

```bash
pytest
```

**PC の IP アドレスは固定にしてください**（ルーターの DHCP 予約など）。ESP32 はその IP に画像を送ります。

---

## 3. 実機なしで試す

### 画像や動画で検知を試す

```bash
python tools/fetch_samples.py          # 猫の写った画像などを samples/ に用意（COCO の一部）
cat-detect check samples/cat --fps 1
cat-detect check samples/cat_and_person --fps 1
cat-detect check 自分で撮った動画.mp4 --save-dir out/   # 枠を描いた画像を out/ に保存
```

出力例:

```
t=   0.00s         000000000575.jpg  watching      cat:0.78
t=   1.00s         000000000599.jpg  watching      cat:0.90
t=   2.00s         000000000650.jpg  spray         cat:0.89 ★散水
```

`check` は散水しません。`-c config.yaml` を付けると、その設定のしきい値で判定します。

### 電池版 ESP32 の真似をして serve を試す

```bash
# ターミナル1（config.yaml の spray.mode を reply にすると「撒いて」と返事をする）
cat-detect serve -c config.yaml

# ターミナル2: 起きた ESP32 のふりをして samples/cat の画像を送る
python tools/fake_esp32_push.py samples/cat --server http://127.0.0.1:8000
```

```
seq=0 000000000575.jpg: watching (猫 1/3)
seq=1 000000000599.jpg: watching (猫 2/3)
seq=2 000000000650.jpg: spray (猫 3/3)
  → ここで 1500 ミリ秒散水
```

`server.token` を設定したら `--token` も付けてください。

### 常時給電版 ESP32 の真似

```bash
python tools/mock_esp32.py --images samples/cat --port 8081
# config.yaml の source.url と spray.url を http://127.0.0.1:8081、spray.mode を http にして
cat-detect run -c config.yaml
```

---

## 4. ESP32 カメラに書き込む

### 4-1. ボードの見分け方

Freenove の「ESP32 カメラ開発ボード」には、主に2種類あります。**ボードの銀色の金属カバーに印字された型名**で見分けてください。

| カバーの印字 | ボード | Arduino IDE のボード選択 |
|---|---|---|
| `ESP32-WROVER-E`（または `-B`） | ESP32-WROVER CAM（FNK0060 系） | **ESP32 Wrover Module** |
| `ESP32-S3-WROOM-1` | ESP32-S3-WROOM CAM（FNK0085 系） | **ESP32S3 Dev Module** |

迷ったら、書き込み時に Arduino IDE の出力に出る `Chip is ESP32-D0WD...`（WROVER 版）か `Chip is ESP32-S3`（S3 版）でも分かります。

ファームウェアはどちらのボードでも同じで、**選んだボードに合わせてカメラのピン設定が自動で切り替わります**（`board_pins.h`）。

### 4-2. Arduino IDE の準備

1. [Arduino IDE 2](https://www.arduino.cc/en/software) を入れる
2. 「ボードマネージャ」で **esp32 by Espressif Systems** をインストール（3.x 系を想定）
3. ボードを USB でつなぐ。Windows でポートが出ないときは、ボードの USB シリアル変換チップ（CH340 または CH343）のドライバを入れる（Freenove のチュートリアルに手順があります）

### 4-3. ツールメニューの設定

**WROVER 版（ESP32 Wrover Module）**

| 項目 | 値 |
|---|---|
| ボード | ESP32 Wrover Module |
| Partition Scheme | Huge APP (3MB No OTA/1MB SPIFFS) |
| PSRAM | Enabled（このボードを選ぶと既定で有効） |
| Upload Speed | 921600（失敗するなら 460800） |

**S3 版（ESP32S3 Dev Module）**

| 項目 | 値 |
|---|---|
| ボード | ESP32S3 Dev Module |
| Flash Size | 8MB |
| PSRAM | **OPI PSRAM** |
| Partition Scheme | 8M with spiffs（または Huge APP） |
| USB CDC On Boot | Disabled（シリアルモニタに何も出ないときは Enabled に変える） |

PSRAM の設定を間違えると、起動時のシリアル出力に `PSRAM: NOT found` と出ます。

### 4-4. 電池版を書き込む（`firmware/esp32_cam_pir_push/`）

1. `secrets.example.h` を同じフォルダに `secrets.h` という名前でコピーし、書き換える（`secrets.h` は git に入りません）
   - `WIFI_SSID` / `WIFI_PASSWORD`: **2.4GHz の Wi-Fi**（ESP32 は 5GHz につながりません）
   - `SERVER_URL`: `cat-detect serve` を動かす PC のアドレス（例 `http://192.168.1.10:8000`）
   - `API_TOKEN`: PC の `server.token` と同じ値（空でも動きます）
   - 固定 IP（任意）: `STATIC_IP` などの4行の `//` を外して書き換えると、起きてから送るまでが速くなります。ルーターが自動で配らない範囲の IP にしてください
2. PC で `cat-detect serve -c config.yaml` を起動しておく
3. Arduino IDE で `esp32_cam_pir_push.ino` を開いて書き込む
4. シリアルモニタ（115200bps）で次のように出れば成功です。電源を入れた直後は、接続確認のために1枚だけ撮って送ります

```
wake #1 (power on)
PSRAM: found
WiFi ok in 2140 ms, IP 192.168.1.50
{"action":"idle","spray":false,"spray_ms":0,"continue":true,...}
sleep (awake 3020 ms)
```

5. PC の `events/` に `..._wake.jpg` ができていれば、PC まで画像が届いています。カメラの向きもこれで確かめられます
6. AM312 の前で手を振ると `wake #2 (pir)` と出て、数枚送ってからまた寝ます

**うまくいかないとき**

| シリアルの表示 | 見るところ |
|---|---|
| `WiFi connect failed` | SSID・パスワード、2.4GHz か、固定 IP の値 |
| `POST failed: -1` | `SERVER_URL` の IP とポート、PC で serve が動いているか、PC のファイアウォール（ポート8000を許可） |
| `POST failed: 401` | `API_TOKEN` と `server.token` が同じか |
| `camera init failed` | ボード選択、PSRAM の設定、カメラのケーブルの差し込み |
| 何度も `wake` と `sleep` を繰り返す | PIR が反応し続けている（AM312 は電源投入後しばらく不安定、日差しや揺れる草にも反応します） |

### 4-5. 常時給電版を書き込む（`firmware/esp32_cam_always_on/`）

コンセントから給電する場合や、カメラの向きを決めるためにブラウザで画像を見たい場合はこちらです。

1. `secrets.example.h` を `secrets.h` にコピーし、Wi-Fi の設定を書く
2. `esp32_cam_always_on.ino` を書き込む。シリアルモニタに `Ready! http://192.168.1.50/capture` と出る
3. ブラウザで `http://192.168.1.50/capture` を開くと画像が出る。`curl http://192.168.1.50/status` で PIR の状態が見える
4. `config.yaml` の `source.type: esp32`、`source.url` をこの IP にして `cat-detect run -c config.yaml`
5. `cat-detect snapshot -c config.yaml` で1枚保存、`cat-detect spray-test -c config.yaml --ms 1000` でポンプを1回試せる

---

## 5. 配線メモ（PIR・ポンプ・電池）

**ESP32 のピンで 12V ポンプを直接回すことはできません。** 3.3V で動く「ロジックレベル MOSFET モジュール」（例: D4184、AO3400 などを使ったもの）をはさんでください。よく見る IRF520 モジュールは 3.3V では十分に ON にならないので向きません。

| つなぐもの | WROVER 版のピン | S3 版のピン |
|---|---|---|
| AM312 の OUT | GPIO13 | GPIO14 |
| MOSFET の入力（ゲート） | GPIO32 | GPIO21 |

- AM312: VCC を 3.3V、GND を GND、OUT を上の表のピンへ。電池版はこのピンでスリープから起きるので、ピンを変えるときは RTC GPIO から選びます（`board_pins.h` のコメント参照）
- **MOSFET のゲートは 10kΩ で GND にプルダウン**してください。起動の一瞬やスリープ中にピンが浮いてポンプが回るのを防ぎます（ファームウェアでもスリープ中は LOW に固定しています）
- ポンプ: 12V 電池 → ポンプ → MOSFET → 12V 電池の GND。**ESP32 の GND と 12V 側の GND はつなぐ**
- ポンプのようなモーターには逆起電力を逃がすダイオードが必要です（モジュールに付いていなければ、ポンプの端子に逆向きに付ける）
- **電池は2系統**: ESP32 用（5V、モバイルバッテリーなど）と、ポンプ用（12V）。ポンプは回すと約1A流れる想定で、同じ電池から取ると ESP32 の電圧が下がって再起動することがあります
- 屋外に置くので、基板と配線は防水ケースに入れてください
- **ピン番号はボードの印字で必ず確かめてください。** 違うピンにつないだら `board_pins.h` を書き換えます

---

## 6. 電池の持ち

### 見積もり（目安）

| 条件 | 1万mAh のモバイルバッテリー |
|---|---|
| 映像を流しっぱなし（常時給電版） | 1日前後 |
| 電池版・スリープ中 15mA | 約18日 |
| 電池版・スリープ中 5mA | 約50日 |
| 電池版・スリープ中 1mA | 約200日 |

前提: 1日30回起きる、1回あたり平均200mAで5秒、表示容量の65%が5Vで使える（3.7V→5V の変換ロス込み）。

**一番効くのはスリープ中の電流**です。ESP32 チップ自体は寝ると 0.01mA 程度ですが、Freenove のボードは電源の LED、電圧レギュレーター、カメラ（電源を切るピンが配線されていない）が電気を食い続けるので、数mA〜十数mA流れると見ています。実際の値は測るしかありません。

ポンプ用の 12V 電池は、1回1.5秒（1Aと仮定）で約0.4mAh なので、回数より自然放電の方が効きます。

### 気をつけること

- **モバイルバッテリーの自動オフ**: 多くの製品は、流れる電流が数十mA を下回ると自動で切れます。そうなると ESP32 は二度と起きません。「低電流モード」付きの製品を選ぶか、リチウム電池＋充電・昇圧モジュールを使ってください
- **電源 LED**: 気になるなら、ボードの電源 LED を外すと数mA減ることがあります（はんだ作業になるので無理はしないでください）
- **冬の寒さ**: リチウム電池は寒いと容量が減ります
- **ソーラー**: 小さなソーラーパネルと充電モジュールを足せば、充電の手間はほぼなくせます

### 実測の方法

**スリープ中の電流（一番大事）**

USB の電流チェッカーは 10mA 単位のものが多く、スリープ中の小さな電流は測れません。テスターの電流レンジ（mA）を使います。

1. USB ケーブルを1本切って 5V の線（赤が多い）だけをテスターにつなぐか、USB の端子を引き出す基板（USB ブレイクアウト）を使い、**テスターを 5V の線に直列に**入れる（テスターの赤プローブを mA 端子に差し替えるのを忘れずに）
2. ESP32 に電源を入れ、シリアルに `sleep` と出てから10秒ほど待って、表示が落ち着いた値を読む。これが `--sleep-ma`
3. 測り終わったら、テスターのプローブを電圧端子に戻す（mA 端子のまま電圧を測るとテスターのヒューズが飛びます）

**1回起きたときの消費**

1. 積算（mAh）が出る USB 電流チェッカーをモバイルバッテリーと ESP32 の間に入れる
2. 積算をリセットし、AM312 の前で10回起こす（毎回 `sleep` まで待つ）
3. 増えた mAh からスリープ分（スリープ電流×経過時間）を引いて10で割る。これが `--wake-mah`
   （簡単にするなら、起きている間の表示電流の平均を `--wake-ma`、シリアルの `awake ... ms` を `--wake-sec` にしてもよい）

**1日に起きる回数**

`cat-detect serve` を数日動かすと、`events/events.jsonl` に起きた記録（wake）が残ります。

**計算**

```bash
python tools/battery_estimate.py --capacity 10000 --sleep-ma 5 --wake-mah 0.3 --events events/events.jsonl
```

```
使える容量     : 6500 mAh
スリープで消費 : 120.0 mAh/日
起きて消費     : 9.0 mAh/日（30.0 回 × 0.300 mAh）
見積もり       : 約 50 日
```

---

## 7. Tapo などの RTSP カメラを使う

ESP32 カメラの代わりに、Tapo などの RTSP 対応カメラの映像で常時見張ることもできます（`cat-detect run`）。

**散水について**: 電池版の ESP32 は寝ているので、PC から「撒いて」と呼びかけられません。RTSP カメラで見張って撒くには、ポンプ側の ESP32 に**常時給電版**（`esp32_cam_always_on`）を書き込み、`spray.mode: http` にしてください。

### 7-1. カメラ側の設定（Tapo）

1. Tapo アプリでカメラを開き、カメラの設定の「高度な設定」から**「カメラアカウント」**でユーザー名とパスワードを作る（Tapo のアカウントとは別物）
2. カメラの IP アドレスを確かめる（アプリの端末情報やルーターの管理画面）
3. URL は次の形です
   - 高画質: `rtsp://ユーザー名:パスワード@IP:554/stream1`
   - 低画質: `rtsp://ユーザー名:パスワード@IP:554/stream2`（**検知にはこちらで十分**。PC も軽い）

### 7-2. Tapo C606 で使えるかの確かめ方

C606 が RTSP に対応しているかは確認できていません。Tapo のバッテリー式カメラは、ほとんどが RTSP に対応していません。次の順に確かめてください。

1. Tapo アプリのカメラ設定に**「カメラアカウント」の項目があるか**。無ければ RTSP 非対応の可能性が高いです
2. PC の [VLC](https://www.videolan.org/) で「メディア」→「ネットワークストリームを開く」に `rtsp://ユーザー名:パスワード@IP:554/stream2` を入れて映像が出るか
3. 映像が出たら、下の設定で `cat-detect snapshot -c config.yaml` を実行して1枚保存できるか

### 7-3. 設定

パスワードは設定ファイルに直接書かず、環境変数で渡せます。

```yaml
source:
  type: rtsp
  rtsp_host: 192.168.1.60
  rtsp_path: stream2
  rtsp_user: ${TAPO_USER}
  rtsp_password: ${TAPO_PASSWORD}
  fps: 3
```

```bash
# Linux
export TAPO_USER=cam TAPO_PASSWORD='パスワード'
# Windows (PowerShell)
$env:TAPO_USER="cam"; $env:TAPO_PASSWORD="パスワード"

cat-detect run -c config.yaml
```

- パスワードに `@` や `:` が入っていても、自動でエスケープします。ログにはパスワードを伏せて出します
- RTSP には人感センサーが無いので、常に `fps` 枚/秒で検知します
- 映像が切れたら `reconnect_sec`（5秒）ごとにつなぎ直します
- 判定が遅れて映像が溜まらないよう、毎回いちばん新しいフレームだけを使います
- URL を丸ごと指定したいときは `rtsp_url: ${CAMERA_URL}` のように書けます（他の rtsp_ 項目より優先）

---

## 8. 本番で動かす

1. `config.yaml` を用意する（電池版なら `server:` と `spray:`、RTSP なら `source:` も）
2. 電池版: ESP32 を置いて、`events/` に残る `_wake.jpg` を見ながらカメラの向きを決め、砂利の範囲を `decision.roi` に書く（左上が 0,0、右下が 1,1 の割合）
3. **数日は `spray.mode: dry_run` のまま**動かし、`events/` の画像で誤検知や見逃しを確かめる
4. 問題なければ `spray.mode` を `reply`（電池版）か `http`（常時給電版）にする

PC の起動時に自動で動かしたいときは、Linux なら systemd、Windows ならタスクスケジューラに `cat-detect serve -c C:\path\to\config.yaml` を登録します。

---

## 9. 設定の調整

| 困りごと | 変える項目 |
|---|---|
| 猫がいないのに撒く | `cat_conf` を上げる（0.6〜0.7）、`required_hits` を増やす、`roi` を狭める、`min_cat_area` を上げる |
| 猫がいるのに撒かない | `cat_conf` を下げる（0.4）、`required_hits` を2にする、`model: yolo11s.pt` にする、カメラを猫に近づける |
| 撒く回数が多すぎてタンクが空になる | `cooldown_sec` を延ばす、`max_sprays_per_hour` を減らす、`duration_ms` を短くする |
| 夜だけ撒きたい | `active_hours: [17, 8]` |
| 犬の散歩の人に気をつけたい | 人を見たら止まります。犬も止めたいなら `block_labels: [person, dog]` |
| 電池がすぐ減る | 起きる回数を `events.jsonl` で確かめ、AM312 の向きを変えて道路や揺れる草を外す。ファームウェアの `MAX_FRAMES` を減らす |

電池版は1回起きて送る枚数が最大8枚なので、`required_hits` を大きくしすぎると撒けなくなります（既定の3枚は約1秒）。

全項目は `config.example.yaml` と `src/cat_detect/config.py` にコメント付きで書いてあります。

---

## 10. 未確認のこと

- **ESP32 のファームウェアは、この開発環境ではビルドできていません**（ビルドに必要なツールを取得できなかったため）。Arduino IDE で書き込むときにエラーが出たら、そのメッセージを教えてください
- 電池版の、起きてから最初の1枚を送るまでの時間と、スリープ中の電流は実機で測っていません（6章の方法で測れます）
- Freenove S3 版のカメラのピン設定は、Freenove の例（CAMERA_MODEL_ESP32S3_EYE）に合わせていますが、実機では試していません
- PIR とポンプの既定ピン（WROVER 版 GPIO13/32、S3 版 GPIO14/21）がボードのヘッダーに出ているかは、ボードの印字で確かめてください
- Tapo C606 が RTSP に対応しているかは分かりません（7-2 の手順で確かめてください）
- 夜の赤外線映像での検知精度は試していません。白黒映像で見逃しが多ければ、大きいモデルにするか、しきい値を下げてください

## ファイル構成

```
src/cat_detect/
  config.py      設定の読み込み（${環境変数} の展開つき）
  server.py      電池版 ESP32 から画像を受け取って判定を返す（serve）
  sources.py     入力元: 常時給電版 ESP32 / RTSP / 動画 / 画像フォルダ（run・check）
  detector.py    YOLO で猫と人を検出
  decision.py    撒くかどうかの判定（しきい値・連続判定・人・クールダウン・回数上限）
  sprayer.py     散水の合図（dry_run / http / reply）
  events.py      散水・見送り・起きた瞬間の記録（画像と JSON Lines）
  app.py         検出→判定→散水をつなぐ本体
  cli.py         コマンド（serve / run / check / spray-test / snapshot）
firmware/
  esp32_cam_pir_push/   電池版（人感センサーで起きて PC に送る）
  esp32_cam_always_on/  常時給電版（PC が取りに行く）
tools/
  fake_esp32_push.py  電池版 ESP32 の真似（serve の確認用）
  mock_esp32.py       常時給電版 ESP32 の真似（run の確認用）
  fetch_samples.py    動作確認用の画像を用意
  battery_estimate.py 電池の持ちの計算
tests/                pytest
```
