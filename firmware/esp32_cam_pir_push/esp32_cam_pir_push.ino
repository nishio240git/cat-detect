// cat-detect 用 ESP32 カメラ兼ポンプ制御ファームウェア（電池版・人感センサーで起きる）
// 対象: Freenove ESP32-WROVER CAM（FNK0060 系）と Freenove ESP32-S3-WROOM CAM（FNK0085 系）
//
// 動き:
//   1. 普段はディープスリープ（Wi-Fi もカメラも止まっている）
//   2. AM312（PIR）が反応すると起きる
//   3. Wi-Fi につなぎ（固定IP・前回のアクセスポイントを覚えて短縮）、カメラを起動
//   4. 1枚撮るごとに家の PC（cat-detect serve）へ送り、返事を見る
//        spray: true    → その場でポンプを spray_ms ミリ秒回す
//        continue: false → 撮るのをやめる（撒いた・人がいた・クールダウン中など）
//   5. PIR が落ち着くのを待って、またスリープ
//
// 電源を入れた直後は、接続確認のために1枚だけ撮って送ります（reason=boot）。
//
// 安全のため、PC から何を言われても
//   - 1回に回すのは最長 MAX_SPRAY_MS まで、1回起きるごとに最大1回
//   - 前回から MIN_SPRAY_INTERVAL_SEC たたないと回さない（スリープをまたいでも数える）
//   - スリープ中はポンプのピンを LOW に固定
// を ESP32 側で守ります。
//
// ★ESP32 のピンで 12V ポンプを直接回すことはできません。ロジックレベル MOSFET モジュールを
//   はさみ、MOSFET のゲートは 10kΩ でプルダウンしてください（README の配線メモ参照）。

#include <WiFi.h>
#include <HTTPClient.h>
#include <sys/time.h>
#include "esp_camera.h"
#include "img_converters.h"
#include "esp_sleep.h"
#include "driver/gpio.h"
#include "driver/rtc_io.h"
#include "board_pins.h"
#include "secrets.h"  // secrets.example.h をコピーして作る（git には入れない）

#define PUMP_ACTIVE_HIGH 1

// ---- 動きの設定 ----
const uint32_t MAX_SPRAY_MS = 5000;
const uint32_t MIN_SPRAY_INTERVAL_SEC = 10;
const int MAX_FRAMES = 8;              // 1回起きたときに送る最大枚数
const uint32_t FRAME_INTERVAL_MS = 300; // 送る間隔（判定の時間を含まない）
const uint32_t MAX_AWAKE_MS = 20000;    // 起きていてよい最長時間
const uint32_t WIFI_FAST_TIMEOUT_MS = 3000;
const uint32_t WIFI_FULL_TIMEOUT_MS = 10000;
const uint32_t HTTP_TIMEOUT_MS = 4000;
const uint32_t PIR_SETTLE_MAX_MS = 30000; // スリープ前に PIR が LOW に戻るのを待つ最長時間
const int SOFT_JPEG_QUALITY = 80;       // JPEG 非対応センサーのときの画質（1〜100、大きいほど高画質）
const int WARMUP_FRAMES = 2;            // 起動直後は露出が合わないので捨てる枚数

// ---- スリープをまたいで覚えておく値 ----
RTC_DATA_ATTR uint32_t wakeCount = 0;
RTC_DATA_ATTR bool haveAp = false;
RTC_DATA_ATTR uint8_t apBssid[6];
RTC_DATA_ATTR int32_t apChannel = 0;
RTC_DATA_ATTR int64_t lastSpraySec = -1000000;

uint32_t awakeStart = 0;

int64_t nowSec() {
  // gettimeofday はディープスリープ中も RTC で進み続ける
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  return (int64_t)tv.tv_sec;
}

void setPump(bool on) {
  digitalWrite(PUMP_PIN, (on == (PUMP_ACTIVE_HIGH == 1)) ? HIGH : LOW);
}

void spray(uint32_t ms) {
  int64_t now = nowSec();
  if (now - lastSpraySec < (int64_t)MIN_SPRAY_INTERVAL_SEC) {
    Serial.println("spray skipped (too soon)");
    return;
  }
  if (ms > MAX_SPRAY_MS) ms = MAX_SPRAY_MS;
  Serial.printf("spray %u ms\n", ms);
  lastSpraySec = now;
  setPump(true);
  delay(ms);
  setPump(false);
}

void beginWifi() {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
#ifdef STATIC_IP
  IPAddress ip, gw, mask, dns;
  ip.fromString(STATIC_IP);
  gw.fromString(STATIC_GATEWAY);
  mask.fromString(STATIC_SUBNET);
  dns.fromString(STATIC_DNS);
  WiFi.config(ip, gw, mask, dns);  // DHCP を待たないぶん速い
#endif
  if (haveAp) {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD, apChannel, apBssid, true);  // スキャンを省く
  } else {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  }
}

bool waitWifi() {
  uint32_t start = millis();
  uint32_t limit = haveAp ? WIFI_FAST_TIMEOUT_MS : WIFI_FULL_TIMEOUT_MS;
  while (WiFi.status() != WL_CONNECTED && millis() - start < limit) delay(20);
  if (WiFi.status() != WL_CONNECTED && haveAp) {
    // アクセスポイントやチャンネルが変わったかもしれないので、普通の接続でやり直す
    Serial.println("fast connect failed, retry full scan");
    haveAp = false;
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < WIFI_FULL_TIMEOUT_MS) delay(20);
  }
  if (WiFi.status() != WL_CONNECTED) return false;
  memcpy(apBssid, WiFi.BSSID(), 6);
  apChannel = WiFi.channel();
  haveAp = true;
  Serial.printf("WiFi ok in %u ms, IP %s\n", millis() - awakeStart, WiFi.localIP().toString().c_str());
  return true;
}

bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM;
  c.pin_d1 = Y3_GPIO_NUM;
  c.pin_d2 = Y4_GPIO_NUM;
  c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM;
  c.pin_d5 = Y7_GPIO_NUM;
  c.pin_d6 = Y8_GPIO_NUM;
  c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;
  c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM;
  c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM;
  c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAMESIZE_VGA;
  c.jpeg_quality = 12;
  c.fb_count = psramFound() ? 2 : 1;
  c.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;
  esp_err_t err = esp_camera_init(&c);
  if (err == ESP_ERR_NOT_SUPPORTED) {
    // GC0308 など、センサー内で JPEG を作れない機種。RGB565 で撮り、送る前に ESP32 で JPEG にする
    // （XCLK は Freenove 公式スケッチと同じ 10MHz）
    Serial.println("sensor has no JPEG, use RGB565 + software JPEG");
    esp_camera_deinit();
    c.pixel_format = PIXFORMAT_RGB565;
    c.xclk_freq_hz = 10000000;
    err = esp_camera_init(&c);
  }
  if (err != ESP_OK) {
    Serial.printf("camera init failed: 0x%x\n", err);
    return false;
  }
  return true;
}

// 返事の JSON から値を取り出す（小さな固定形式なのでライブラリを使わない）
int jsonValueAt(const String &body, const char *key) {
  String k = String("\"") + key + "\"";
  int i = body.indexOf(k);
  if (i < 0) return -1;
  i += k.length();
  while (i < (int)body.length() && (body[i] == ' ' || body[i] == ':')) i++;
  return i;
}

bool jsonBool(const String &body, const char *key) {
  int i = jsonValueAt(body, key);
  return i >= 0 && body.startsWith("true", i);
}

long jsonLong(const String &body, const char *key) {
  int i = jsonValueAt(body, key);
  return i >= 0 ? body.substring(i).toInt() : 0;
}

// 1枚送って返事を受け取る。失敗したら空文字
String sendFrame(uint8_t *jpg, size_t len, int seq, const char *reason) {
  HTTPClient http;
  String url = String(SERVER_URL) + "/api/frame?device=" + DEVICE_ID + "&wake=" + wakeCount + "&seq=" + seq + "&reason=" + reason;
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  if (!http.begin(url)) return "";
  http.addHeader("Content-Type", "image/jpeg");
  http.addHeader("X-Motion", digitalRead(PIR_PIN) == HIGH ? "1" : "0");
  if (strlen(API_TOKEN) > 0) http.addHeader("X-Token", API_TOKEN);
  int code = http.POST(jpg, len);
  String body = code == 200 ? http.getString() : "";
  if (code != 200) Serial.printf("POST failed: %d\n", code);
  http.end();
  return body;
}

void runSession(const char *reason, int maxFrames) {
  for (int i = 0; i < WARMUP_FRAMES; i++) {
    camera_fb_t *fb = esp_camera_fb_get();
    if (fb) esp_camera_fb_return(fb);
  }
  int failures = 0;
  bool sprayed = false;
  uint32_t lastMotion = millis();
  for (int seq = 0; seq < maxFrames && millis() - awakeStart < MAX_AWAKE_MS; seq++) {
    uint32_t t0 = millis();
    camera_fb_t *fb = esp_camera_fb_get();
    if (!fb) {
      Serial.println("capture failed");
      if (++failures >= 2) break;
      continue;
    }
    uint8_t *jpg = fb->buf;
    size_t len = fb->len;
    bool converted = fb->format != PIXFORMAT_JPEG;
    if (converted && !frame2jpg(fb, SOFT_JPEG_QUALITY, &jpg, &len)) {
      esp_camera_fb_return(fb);
      Serial.println("JPEG conversion failed");
      if (++failures >= 2) break;
      continue;
    }
    String body = sendFrame(jpg, len, seq, reason);
    if (converted) free(jpg);  // frame2jpg が確保したぶん
    esp_camera_fb_return(fb);
    if (body.length() == 0) {
      if (++failures >= 2) break;  // PC が落ちている・つながらない
      continue;
    }
    Serial.println(body);
    if (!sprayed && jsonBool(body, "spray")) {
      spray((uint32_t)jsonLong(body, "spray_ms"));
      sprayed = true;
    }
    if (!jsonBool(body, "continue")) break;
    if (digitalRead(PIR_PIN) == HIGH) lastMotion = millis();
    if (seq >= 3 && millis() - lastMotion > 3000) break;  // しばらく動きがない
    uint32_t spent = millis() - t0;
    if (spent < FRAME_INTERVAL_MS) delay(FRAME_INTERVAL_MS - spent);
  }
}

void goToSleep() {
  esp_camera_deinit();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);

  // PIR が HIGH のまま寝るとすぐ起きてしまうので、LOW に戻るのを待つ
  uint32_t start = millis();
  while (digitalRead(PIR_PIN) == HIGH && millis() - start < PIR_SETTLE_MAX_MS) delay(50);

  // スリープ中もポンプのピンを LOW に固定する
  setPump(false);
  gpio_hold_en((gpio_num_t)PUMP_PIN);

  // PIR（RTC GPIO）が HIGH になったら起きる
  rtc_gpio_pullup_dis((gpio_num_t)PIR_PIN);
  rtc_gpio_pulldown_en((gpio_num_t)PIR_PIN);
  esp_sleep_enable_ext0_wakeup((gpio_num_t)PIR_PIN, 1);
  Serial.printf("sleep (awake %u ms)\n", millis() - awakeStart);
  Serial.flush();
  esp_deep_sleep_start();
}

void setup() {
  awakeStart = millis();
  gpio_hold_dis((gpio_num_t)PUMP_PIN);
  pinMode(PUMP_PIN, OUTPUT);
  setPump(false);
  pinMode(PIR_PIN, INPUT);

  Serial.begin(115200);
  esp_sleep_wakeup_cause_t cause = esp_sleep_get_wakeup_cause();
  bool byPir = cause == ESP_SLEEP_WAKEUP_EXT0;
  wakeCount++;
  Serial.printf("\nwake #%u (%s)\n", wakeCount, byPir ? "pir" : "power on");

  beginWifi();          // Wi-Fi の接続を始めてから
  bool cam = initCamera();  // その間にカメラを起動する
  if (!byPir) Serial.printf("PSRAM: %s\n", psramFound() ? "found" : "NOT found (check Tools > PSRAM)");
  if (cam && waitWifi()) {
    runSession(byPir ? "pir" : "boot", byPir ? MAX_FRAMES : 1);
  } else {
    Serial.println(cam ? "WiFi connect failed (check secrets.h / 2.4GHz)" : "camera failed");
  }
  goToSleep();
}

void loop() {
  // ここには来ない
}
