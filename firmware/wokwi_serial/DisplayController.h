#pragma once

#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Arduino.h>
#include <ArduinoJson.h>
#include <Wire.h>

// Read-only observability. This controller NEVER mutates parking state, GPIO,
// command acknowledgements or NVS. A missing OLED is not a transport failure.
class DisplayController {
 public:
  static constexpr int SDA_PIN = 21;
  static constexpr int SCL_PIN = 22;
  static constexpr uint8_t I2C_ADDRESS = 0x3C;

  DisplayController() : display_(128, 64, &Wire, -1) {}

  bool begin() {
    if (enabled_) return true;
    if (!wireStarted_) {
      Wire.begin(SDA_PIN, SCL_PIN);
      Wire.setClock(100000);
      wireStarted_ = true;
    }
    probeAttempted_ = true;
    lastProbeMs_ = millis();
    Wire.beginTransmission(I2C_ADDRESS);
    i2cDeviceFound_ = (Wire.endTransmission() == 0);
    if (!i2cDeviceFound_) return false;

    enabled_ = display_.begin(SSD1306_SWITCHCAPVCC, I2C_ADDRESS, true, false);
    if (!enabled_) return false;

    display_.setTextColor(SSD1306_WHITE);
    display_.setTextSize(1);
    display_.setTextWrap(false);
    display_.clearDisplay();
    display_.setCursor(0, 0);
    display_.print("SMART PARKING V3");
    display_.setCursor(0, 16);
    display_.print("OLED CONNECTED");
    display_.setCursor(0, 32);
    display_.print("READING SWITCHES...");
    display_.display();
    lastRenderedKey_ = "";
    hasRendered_ = false;
    return true;
  }

  // The Wokwi I2C component may come up after firmware setup. Retry without
  // blocking telemetry, commands or GPIO sampling. No duplicate serial client.
  void ensureReady(uint32_t nowMs) {
    if (enabled_) return;
    if (probeAttempted_ && nowMs - lastProbeMs_ < RETRY_INTERVAL_MS) return;
    begin();
  }

  bool ready() const { return enabled_; }
  bool i2cDeviceFound() const { return i2cDeviceFound_; }
  uint32_t lastProbeMs() const { return lastProbeMs_; }

  void commandAccepted() {
    lastCommandStatus_ = "ACCEPT";
    setNotice("CMD ACCEPTED", 700);
  }
  void commandExecuted() {
    lastCommandStatus_ = "EXEC";
    setNotice("CMD EXECUTED", 1800);
  }
  void commandDuplicate() {
    lastCommandStatus_ = "DUP";
    setNotice("CMD DUPLICATE", 1800);
  }
  void commandRejected(const String &reason, const char *diagnosticCode = nullptr) {
    (void)reason;
    lastCommandStatus_ = "REJECT";
    const String suffix = diagnosticCode ? String(diagnosticCode) : String("");
    setNotice(suffix.length() ? String("ERR:") + suffix : "CMD REJECTED", 2200);
  }

  void update(const JsonDocument &state, const int gpioStable[10], bool inputBaselineReady, bool storageFault,
              bool online, bool sessionSynced, uint32_t nowMs) {
    if (!enabled_) return;
    const String key = renderKey(state, gpioStable, inputBaselineReady, storageFault,
                                 online, sessionSynced, nowMs);
    if (key == lastRenderedKey_) return;
    if (hasRendered_ && nowMs - lastRenderAt_ < MIN_REDRAW_INTERVAL_MS) return;
    renderMain(state, gpioStable, inputBaselineReady, storageFault,
               online, sessionSynced, nowMs);
    lastRenderedKey_ = key;
    lastRenderAt_ = nowMs;
    hasRendered_ = true;
  }

 private:
  static constexpr uint32_t MIN_REDRAW_INTERVAL_MS = 180;
  static constexpr uint32_t RETRY_INTERVAL_MS = 2000;

  Adafruit_SSD1306 display_;
  bool enabled_ = false;
  bool wireStarted_ = false;
  bool probeAttempted_ = false;
  bool i2cDeviceFound_ = false;
  bool hasRendered_ = false;
  uint32_t lastProbeMs_ = 0;
  uint32_t lastRenderAt_ = 0;
  uint32_t noticeUntil_ = 0;
  String notice_;
  String lastCommandStatus_ = "--";
  String lastRenderedKey_;

  void setNotice(const String &message, uint32_t durationMs) {
    notice_ = message;
    noticeUntil_ = millis() + durationMs;
    lastRenderedKey_ = "";
  }
  bool noticeActive(uint32_t nowMs) const {
    return notice_.length() && static_cast<int32_t>(nowMs - noticeUntil_) < 0;
  }
  static char digit(int signal) {
    if (signal < 0) return '?';
    return signal ? '1' : '0';
  }
  static int committedLevel(const JsonDocument &state, int index) {
    if (index < 6) {
      const String slot = String("P") + String(index + 1);
      return state["slots"][slot].isNull() ? 0 : 1;
    }
    if (index == 6) return state["entry"]["A"].as<bool>() ? 1 : 0;
    if (index == 7) return state["entry"]["B"].as<bool>() ? 1 : 0;
    if (index == 8) return state["exit"]["A"].as<bool>() ? 1 : 0;
    return state["exit"]["B"].as<bool>() ? 1 : 0;
  }
  static String levels(const int gpioStable[10], int start, int count) {
    String s;
    for (int i = start; i < start + count; ++i) s += digit(gpioStable[i]);
    return s;
  }
  static String committed(const JsonDocument &state, int start, int count) {
    String s;
    for (int i = start; i < start + count; ++i) s += digit(committedLevel(state, i));
    return s;
  }
  static String gateState(const JsonDocument &state, const char *gate) {
    return state[gate]["state"].as<String>() == "OPEN" ? "OPEN" : "CLOSE";
  }
  static bool mismatch(const JsonDocument &state, const int gpioStable[10]) {
    for (int i = 0; i < 10; ++i) {
      if (gpioStable[i] < 0 || gpioStable[i] != committedLevel(state, i)) return true;
    }
    return false;
  }

  String renderKey(const JsonDocument &state, const int gpioStable[10],
                   bool inputBaselineReady, bool storageFault, bool online,
                   bool sessionSynced, uint32_t nowMs) const {
    String key = String(state["run_id"].as<String>()) + "|" +
                 String(state["seq"] | 0) + "|" +
                 (inputBaselineReady ? "1" : "0") + (storageFault ? "E" : "O") + "|" +
                 (online ? "1" : "0") + (sessionSynced ? "1" : "0") + "|";
    key += levels(gpioStable, 0, 10);
    key += String("|") + lastCommandStatus_;
    key += (noticeActive(nowMs) ? String("|") + notice_ : String("|DONE"));
    return key;
  }

  void line(int y, const String &str) {
    display_.setCursor(0, y);
    display_.print(str.substring(0, 21));
  }
  void renderMain(const JsonDocument &state, const int gpioStable[10],
                  bool inputBaselineReady, bool storageFault, bool online,
                  bool sessionSynced, uint32_t nowMs) {
    int occupied = 0;
    for (int i = 0; i < 6; ++i) occupied += committedLevel(state, i);

    display_.clearDisplay();
    line(0, "SMART PARKING V3");
    if (state["demo"].is<JsonObject>()) {
      line(8, "VIRTUAL SENSOR");
      line(16, state["demo"]["status"].as<String>());
      line(24, state["demo"]["command"].as<String>());
    } else {
    line(8,  String("SW P:") + levels(gpioStable, 0, 6));
    line(16, String("FW P:") + committed(state, 0, 6));
    line(24, String("SW IN:") + levels(gpioStable, 6, 2) +
             " OUT:" + levels(gpioStable, 8, 2));
    line(32, String("FW IN:") + committed(state, 6, 2) +
             " OUT:" + committed(state, 8, 2));
    }
    line(40, String("GATE I:") + gateState(state, "entry") +
             " O:" + gateState(state, "exit"));
    line(48, String("OCC:") + String(occupied) + "/6 SEQ:" + String(state["seq"] | 0));
    if (storageFault) {
      line(56, "ERROR: NVS STORAGE");
    } else if (!inputBaselineReady) {
      line(56, "BOOT: INPUT SYNC");
    } else if (noticeActive(nowMs)) {
      line(56, notice_);
    } else if (!state["demo"].is<JsonObject>() && mismatch(state, gpioStable)) {
      line(56, "SW/FW DIFF - CHECK");
    } else {
      line(56, String("NET:") + (!online ? "OFF" : !sessionSynced ? "SYNC" : "ON") +
               " CMD:" + lastCommandStatus_);
    }
    display_.display();
  }
};
