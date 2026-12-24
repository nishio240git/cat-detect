// このファイルを secrets.h という名前でコピーして、値を書き換えてください。
// secrets.h は .gitignore に入っているので GitHub には上がりません。
#pragma once

#define WIFI_SSID "your-ssid"
#define WIFI_PASSWORD "your-password"

// cat-detect serve を動かす家の PC のアドレス（PC の IP は固定にしておく）
#define SERVER_URL "http://192.168.1.10:8000"

// PC 側の server.token と同じ値。空文字ならトークン確認をしない
#define API_TOKEN ""

// 複数台にするときの見分け用（英数字）
#define DEVICE_ID "garden"

// 固定 IP にすると DHCP を待たないぶん、起きてから送るまでが速くなる。
// 使うときは下の4行の先頭の // を外し、家のネットワークに合わせて書き換える
// （ルーターが配らない範囲の IP にすること）。
// #define STATIC_IP "192.168.1.50"
// #define STATIC_GATEWAY "192.168.1.1"
// #define STATIC_SUBNET "255.255.255.0"
// #define STATIC_DNS "192.168.1.1"
