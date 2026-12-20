// Wokwi Website, Phase 1 connectivity probe.
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <esp_system.h>
#include <time.h>
#include "trust_roots.h"

String host, sessionId, token, bootId;
uint32_t counter = 0;

String readLine(const char *prompt) {
  Serial.println(prompt);
  while (!Serial.available()) delay(20);
  String line = Serial.readStringUntil('\n');
  line.trim();
  return line;
}

String uuid() {
  uint8_t b[16];
  esp_fill_random(b, sizeof b);
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  char out[37];
  snprintf(out, sizeof out,
    "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
    b[0],b[1],b[2],b[3],b[4],b[5],b[6],b[7],b[8],b[9],b[10],b[11],b[12],b[13],b[14],b[15]);
  return String(out);
}

bool post(const char *operation, JsonDocument &body, JsonDocument &response) {
  Serial.printf("NET operation=%s wifi_status=%d\n", operation, (int)WiFi.status());
  if (WiFi.status() != WL_CONNECTED) return false;

  IPAddress resolved;
  if (!WiFi.hostByName(host.c_str(), resolved)) {
    Serial.printf("DNS host=%s result=FAIL\n", host.c_str());
    return false;
  }
  String ip = resolved.toString();
  Serial.printf("DNS host=%s result=OK ip=%s\n", host.c_str(), ip.c_str());

  WiFiClient tcp;
  int tcpConnected = tcp.connect(resolved, 443, 6000);
  Serial.printf("TCP ip=%s port=443 result=%d\n", ip.c_str(), tcpConnected);
  tcp.stop();
  if (!tcpConnected) return false;

  String url = "https://" + host + ":443/device/" + operation;
  WiFiClientSecure tls;
  tls.setCACert(PROBE_ROOTS);
  tls.setHandshakeTimeout(10);
  HTTPClient http;
  http.setConnectTimeout(6000);
  http.setTimeout(6000);
  if (!http.begin(tls, url)) {
    Serial.printf("HTTP_BEGIN=FAIL url=%s\n", url.c_str());
    return false;
  }
  Serial.printf("HTTP_BEGIN=OK url=%s\n", url.c_str());
  Serial.printf("TLS_CONNECT_BEGIN host=%s port=443 timeout_s=10\n", host.c_str());
  Serial.flush();

  uint32_t tlsStarted = millis();
  int tlsConnected = tls.connect(host.c_str(), 443, 6000);
  char tlsError[128] = {};
  int tlsErrorCode = tls.lastError(tlsError, sizeof(tlsError));
  Serial.printf("TLS_CONNECT_END elapsed_ms=%lu result=%d error_code=%d error=%s\n",
                (unsigned long)(millis() - tlsStarted), tlsConnected, tlsErrorCode, tlsError);
  Serial.flush();
  if (!tlsConnected) {
    http.end();
    return false;
  }

  http.addHeader("Authorization", "Bearer " + token);
  http.addHeader("Content-Type", "application/json");
  body["device"] = "ESP32-WOKWI-PROBE";
  body["session"] = sessionId;
  body["boot"] = bootId;
  body["counter"] = ++counter;
  String payload;
  serializeJson(body, payload);
  Serial.printf("HTTP_POST_BEGIN method=POST url=%s bytes=%u\n",
                url.c_str(), (unsigned)payload.length());
  Serial.flush();
  uint32_t postStarted = millis();
  int status = http.POST(payload);
  Serial.printf("HTTP_POST_END elapsed_ms=%lu status=%d\n",
                (unsigned long)(millis() - postStarted), status);
  Serial.flush();
  if (status < 0) {
    String httpError = HTTPClient::errorToString(status);
    tlsError[0] = '\0';
    tlsErrorCode = tls.lastError(tlsError, sizeof(tlsError));
    Serial.printf("HTTP_ERROR code=%d error=%s TLS_error_code=%d TLS_error=%s\n",
                  status, httpError.c_str(), tlsErrorCode, tlsError);
  }
  bool ok = status == 200 && !deserializeJson(response, http.getString());
  Serial.printf("utc=%ld boot=%s %s HTTP=%d\n", (long)time(nullptr), bootId.c_str(), operation, status);
  http.end();
  return ok;
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  host = readLine("Tunnel hostname only (no scheme/path)");
  if ((!host.endsWith(".trycloudflare.com") && !host.endsWith(".devtunnels.ms")
       && !host.endsWith(".ngrok-free.dev"))
      || host.length() > 100) return;
  for (unsigned i=0; i<host.length(); i++) {
    char c=host[i];
    if (!(isalnum(c) || c=='-' || c=='.')) return;
  }
  sessionId = readLine("Session UUID");
  token = readLine("Temporary demo token (do not save in sketch)");
  WiFi.begin("Wokwi-GUEST", "", 6);
  for (int i=0;i<100 && WiFi.status()!=WL_CONNECTED;i++) delay(200);
  if (WiFi.status()!=WL_CONNECTED) { Serial.println("WiFi timeout"); return; }
  configTime(0, 0, "time.cloudflare.com","pool.ntp.org");
  for (int i=0;i<120 && time(nullptr)<1700000000;i++) delay(250);
  if (time(nullptr)<1700000000) { Serial.println("Clock unavailable"); return; }
  bootId = uuid();
  JsonDocument req, res;
  if (!post("ready", req, res)) return;
  if (!post("poll", req, res) || !res["request_id"].is<const char*>() || !res["nonce"].is<const char*>()) return;
  String id=res["request_id"].as<String>();
  req["request_id"]=id;
  req["answer"]=res["nonce"].as<String>();
  Serial.println("Challenge " + id);
  if (!post("result",req,res)) return;
  Serial.println("Bridge acknowledged reply " + id);
  req.clear();
  req["uptime_ms"]=millis();
  post("telemetry",req,res);
}
void loop() { delay(1000); }
