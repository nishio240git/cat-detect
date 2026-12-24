// cat-detect 用 ESP32 カメラ兼ポンプ制御ファームウェア（常時給電版）
// 電池で動かすなら esp32_cam_pir_push を使ってください。
// 対象: Freenove ESP32-WROVER CAM（FNK0060 系）と Freenove ESP32-S3-WROOM CAM（FNK0085 系）
//
//   GET  /capture         最新の JPEG を返す（ヘッダー X-Motion: 1/0 に PIR の状態）
//   GET  /status          {"motion":true,"pump_on":false,...}
//   POST /spray?ms=1500   ポンプを指定ミリ秒だけ回す（ヘッダー X-Token が必要な場合あり）
//   POST /stop            ポンプをすぐ止める
//
// 安全のため、PC から何を言われても
//   - 1回に回すのは最長 MAX_SPRAY_MS まで
//   - 前回から MIN_SPRAY_INTERVAL_MS たたないと回さない（429 を返す）
//   - 起動直後・Wi-Fi 切断中もポンプは自動で止まる
// を ESP32 側で守ります。
//
// ★ESP32 のピンで 12V ポンプを直接回すことはできません。ロジックレベル MOSFET モジュールか
//   リレーモジュールをはさんでください（README の配線メモ参照）。

#include <WiFi.h>
#include <WebServer.h>
#include "esp_camera.h"
#include "secrets.h"  // secrets.example.h をコピーして作る（git には入れない）

#include "board_pins.h"  // ボードごとのカメラ・PIR・ポンプのピン

#define PUMP_ACTIVE_HIGH 1  // LOW で ON になるリレーモジュールなら 0 にする

// ---- 安全設定 ----
const uint32_t MAX_SPRAY_MS = 5000;
const uint32_t MIN_SPRAY_INTERVAL_MS = 10000;

WebServer server(80);

bool motion = false;
uint32_t lastMotionMs = 0;
bool everMotion = false;

bool pumpOn = false;
uint32_t pumpStartMs = 0;
uint32_t pumpDurationMs = 0;
uint32_t lastSprayMs = 0;
bool everSprayed = false;
uint32_t sprayCount = 0;

void setPump(bool on) {
  pumpOn = on;
  digitalWrite(PUMP_PIN, (on == (PUMP_ACTIVE_HIGH == 1)) ? HIGH : LOW);
}

bool authorized() {
  if (strlen(API_TOKEN) == 0) return true;
  return server.header("X-Token") == String(API_TOKEN);
}

void sendJson(int code, const String &body) {
  server.sendHeader("Cache-Control", "no-store");
  server.send(code, "application/json", body);
}

void handleCapture() {
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) {
    server.send(503, "text/plain", "capture failed");
    return;
  }
  server.sendHeader("X-Motion", motion ? "1" : "0");
  server.sendHeader("Cache-Control", "no-store");
  server.send_P(200, "image/jpeg", (const char *)fb->buf, fb->len);
  esp_camera_fb_return(fb);
}

void handleStatus() {
  uint32_t now = millis();
  String body = "{";
  body += "\"motion\":" + String(motion ? "true" : "false");
  body += ",\"last_motion_ms_ago\":" + String(everMotion ? (long)(now - lastMotionMs) : -1L);
  body += ",\"pump_on\":" + String(pumpOn ? "true" : "false");
  body += ",\"sprays\":" + String(sprayCount);
  body += ",\"uptime_ms\":" + String(now);
  body += ",\"rssi\":" + String(WiFi.RSSI());
  body += "}";
  sendJson(200, body);
}

void handleSpray() {
  if (!authorized()) {
    sendJson(401, "{\"ok\":false,\"error\":\"bad token\"}");
    return;
  }
  uint32_t now = millis();
  if (everSprayed && now - lastSprayMs < MIN_SPRAY_INTERVAL_MS) {
    sendJson(429, "{\"ok\":false,\"error\":\"too soon\"}");
    return;
  }
  long ms = server.hasArg("ms") ? server.arg("ms").toInt() : 1000;
  if (ms <= 0) {
    sendJson(400, "{\"ok\":false,\"error\":\"bad ms\"}");
    return;
  }
  if ((uint32_t)ms > MAX_SPRAY_MS) ms = MAX_SPRAY_MS;
  pumpStartMs = now;
  pumpDurationMs = (uint32_t)ms;
  lastSprayMs = now;
  everSprayed = true;
  sprayCount++;
  setPump(true);
  Serial.printf("spray %ld ms\n", ms);
  sendJson(200, "{\"ok\":true,\"ms\":" + String(ms) + "}");
}

void handleStop() {
  if (!authorized()) {
    sendJson(401, "{\"ok\":false,\"error\":\"bad token\"}");
    return;
  }
  setPump(false);
  sendJson(200, "{\"ok\":true}");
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
  c.frame_size = FRAMESIZE_VGA;  // 640x480。検知にはこれで十分
  c.jpeg_quality = 12;
  c.fb_count = psramFound() ? 2 : 1;
  c.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;  // 古いフレームを返さない
  esp_err_t err = esp_camera_init(&c);
  if (err != ESP_OK) {
    Serial.printf("camera init failed: 0x%x\n", err);
    return false;
  }
  return true;
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("WiFi connecting");
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Ready! http://");
    Serial.print(WiFi.localIP());
    Serial.println("/capture");
  } else {
    Serial.println("WiFi connect failed (check secrets.h / 2.4GHz)");
  }
}

void setup() {
  // 何より先にポンプを止める
  pinMode(PUMP_PIN, OUTPUT);
  setPump(false);
  pinMode(PIR_PIN, INPUT);

  Serial.begin(115200);
  delay(200);
  Serial.printf("PSRAM: %s\n", psramFound() ? "found" : "NOT found (check Tools > PSRAM)");
  if (!initCamera()) {
    delay(3000);
    ESP.restart();
  }
  connectWifi();

  const char *headers[] = {"X-Token"};
  server.collectHeaders(headers, 1);
  server.on("/capture", HTTP_GET, handleCapture);
  server.on("/status", HTTP_GET, handleStatus);
  server.on("/spray", HTTP_POST, handleSpray);
  server.on("/stop", HTTP_POST, handleStop);
  server.onNotFound([]() { server.send(404, "text/plain", "not found"); });
  server.begin();
}

uint32_t lastWifiCheckMs = 0;

void loop() {
  uint32_t now = millis();

  // ポンプの自動停止（millis の桁あふれにも強い書き方）
  if (pumpOn && now - pumpStartMs >= pumpDurationMs) {
    setPump(false);
  }

  // PIR
  motion = digitalRead(PIR_PIN) == HIGH;
  if (motion) {
    lastMotionMs = now;
    everMotion = true;
  }

  // Wi-Fi が切れたらポンプを止めてつなぎ直す
  if (now - lastWifiCheckMs > 5000) {
    lastWifiCheckMs = now;
    if (WiFi.status() != WL_CONNECTED) {
      setPump(false);
      WiFi.reconnect();
    }
  }

  server.handleClient();
  delay(2);
}
