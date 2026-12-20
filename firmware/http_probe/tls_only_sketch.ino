#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <time.h>
#include "trust_roots.h"

String tunnelHost;

String readLine(const char *prompt) {
  Serial.println(prompt);
  while (!Serial.available()) delay(20);
  String line = Serial.readStringUntil('\n');
  line.trim();
  return line;
}

bool validTunnelHost(const String &host) {
  if (!host.endsWith(".ngrok-free.dev") || host.length() > 253 ||
      host.startsWith(".") || host.endsWith(".")) return false;
  for (size_t i = 0; i < host.length(); ++i) {
    char c = host[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '-' || c == '.')) return false;
    if (c == '.' && i > 0 && host[i - 1] == '.') return false;
  }
  return true;
}

bool probeTls(const char *label, const char *host) {
  IPAddress address;
  if (!WiFi.hostByName(host, address)) {
    Serial.printf("DNS endpoint=%s host=%s result=FAIL\n", label, host);
    return false;
  }
  Serial.printf("DNS endpoint=%s host=%s result=OK ip=%s\n",
                label, host, address.toString().c_str());

  WiFiClientSecure tls;
  tls.setCACert(PROBE_ROOTS);
  tls.setHandshakeTimeout(10);
  Serial.printf("TLS_BEGIN endpoint=%s host=%s port=443 timeout_s=10\n", label, host);
  Serial.flush();
  uint32_t started = millis();
  int connected = tls.connect(host, 443, 10000);
  char error[128] = {};
  int errorCode = tls.lastError(error, sizeof(error));
  Serial.printf("TLS_END endpoint=%s elapsed_ms=%lu result=%d error_code=%d error=%s\n",
                label, (unsigned long)(millis() - started), connected, errorCode, error);
  Serial.flush();
  tls.stop();
  return connected == 1;
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  tunnelHost = readLine("ngrok hostname only (no scheme/path)");
  if (!validTunnelHost(tunnelHost)) {
    Serial.println("CONFIG=FAIL expected a hostname ending in .ngrok-free.dev");
    return;
  }

  WiFi.begin("Wokwi-GUEST", "", 6);
  for (int i = 0; i < 100 && WiFi.status() != WL_CONNECTED; ++i) delay(200);
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WIFI=FAIL");
    return;
  }
  Serial.printf("WIFI=PASS channel=6 ip=%s\n", WiFi.localIP().toString().c_str());

  configTime(0, 0, "time.cloudflare.com", "pool.ntp.org");
  for (int i = 0; i < 120 && time(nullptr) < 1700000000; ++i) delay(250);
  if (time(nullptr) < 1700000000) {
    Serial.println("NTP=FAIL");
    return;
  }
  Serial.println("NTP=PASS");

  bool stable = probeTls("stable", "www.google.com");
  bool tunnel = probeTls("ngrok", tunnelHost.c_str());
  Serial.printf("TLS_SUMMARY stable=%s ngrok=%s\n",
                stable ? "PASS" : "FAIL", tunnel ? "PASS" : "FAIL");
}

void loop() {
  delay(1000);
}
