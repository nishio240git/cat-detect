// ボードごとのピン設定（esp32_cam_always_on と esp32_cam_pir_push で同じ内容）
#pragma once

// Arduino IDE で選んだボードから自動で切り替わる。
//   ESP32 Wrover Module   → Freenove ESP32-WROVER CAM（FNK0060 系）
//   ESP32S3 Dev Module    → Freenove ESP32-S3-WROOM CAM（FNK0085 系）
// PIR とポンプのピンは、カメラ・SDカード・USB と重ならない空きピンを既定にしている。
// 実際につないだピンに合わせて書き換えてください。
// 電池版（esp32_cam_pir_push）では PIR のピンでスリープから起きるので、PIR_PIN は
// RTC GPIO（ESP32: 0,2,4,12-15,25-27,32-39 / ESP32-S3: 0-21）から選んでください。
#if CONFIG_IDF_TARGET_ESP32S3
#define PIR_PIN 14
#define PUMP_PIN 21
// Freenove ESP32-S3-WROOM CAM（Freenove の例では CAMERA_MODEL_ESP32S3_EYE と同じ）
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 15
#define SIOD_GPIO_NUM 4
#define SIOC_GPIO_NUM 5
#define Y9_GPIO_NUM 16
#define Y8_GPIO_NUM 17
#define Y7_GPIO_NUM 18
#define Y6_GPIO_NUM 12
#define Y5_GPIO_NUM 10
#define Y4_GPIO_NUM 8
#define Y3_GPIO_NUM 9
#define Y2_GPIO_NUM 11
#define VSYNC_GPIO_NUM 6
#define HREF_GPIO_NUM 7
#define PCLK_GPIO_NUM 13
#else
#define PIR_PIN 13   // AM312 の OUT
#define PUMP_PIN 32  // MOSFET / リレーの入力
// Freenove ESP32-WROVER CAM（Freenove の例では CAMERA_MODEL_WROVER_KIT と同じ）
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 21
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 19
#define Y4_GPIO_NUM 18
#define Y3_GPIO_NUM 5
#define Y2_GPIO_NUM 4
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22
#endif

