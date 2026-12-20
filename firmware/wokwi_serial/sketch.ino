#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <Preferences.h>
#include <esp_system.h>
#include <sys/time.h>
#include <time.h>
#include "DisplayController.h"

#ifndef PARKING_PHYSICAL_INPUT
#define PARKING_PHYSICAL_INPUT 0
#endif
constexpr bool virtualMode = !PARKING_PHYSICAL_INPUT;
constexpr char DEVICE_ID[] = "ESP32-WOKWI-01";
constexpr char LAYOUT_ID[] = "local-six-v1";
constexpr int SCHEMA_VERSION = 3;
constexpr size_t MAX_FRAME_BYTES = 64 * 1024;
constexpr size_t MAX_RECEIPTS = 32;
constexpr size_t MAX_DEPARTED = 16;
constexpr int SLOT_COUNT = 6;
constexpr int SENSOR_COUNT = 10;
constexpr int SERVO_CLOSED = 0;
constexpr int SERVO_OPEN = 90;
constexpr uint32_t SERIAL_ONLINE_TIMEOUT_MS = 6000;

const char *const SLOT_NAMES[SLOT_COUNT] = {"P1", "P2", "P3", "P4", "P5", "P6"};
const char *const SLOT_SENSORS[SLOT_COUNT] = {
  "IR_P1", "IR_P2", "IR_P3", "IR_P4", "IR_P5", "IR_P6"
};
const char *const SENSOR_NAMES[SENSOR_COUNT] = {
  "IR_P1", "IR_P2", "IR_P3", "IR_P4", "IR_P5", "IR_P6",
  "IN_A", "IN_B", "OUT_A", "OUT_B"
};
const int SENSOR_PINS[SENSOR_COUNT] = {
  13, 14, 18, 16, 17, 27, 19, 23, 32, 33
};
const int ENTRY_SERVO_PIN = 25;
const int EXIT_SERVO_PIN = 26;

Preferences preferences;
Servo entryServo;
Servo exitServo;
DisplayController displayController;
JsonDocument stateDoc;
JsonDocument resultDoc;
JsonDocument receiptsDoc;
String bootId;
String activeSession;
bool storageFault = false;
int stableInputs[SENSOR_COUNT] = {};
int candidateInputs[SENSOR_COUNT] = {};
unsigned long inputChangedAt[SENSOR_COUNT] = {};
unsigned long lastInputReconcileAt[SENSOR_COUNT] = {};
// Wait for real GPIO levels to settle before reconciling persisted NVS on boot.
// -1 means not yet stable; PONG/OLED expose that the input baseline is pending.
bool inputBaselineReady = false;
constexpr unsigned long INPUT_DEBOUNCE_MS = 60;
constexpr unsigned long INPUT_RECONCILE_RETRY_MS = 250;
unsigned long nextHelloAt = 0;
unsigned long nextTelemetryAt = 0;
unsigned long lastClockSyncAt = 0;
unsigned long lastPingAt = 0;
bool clockSynchronized = false;
bool hasReceivedPing = false;

String makeUuid() {
  uint8_t bytes[16];
  esp_fill_random(bytes, sizeof(bytes));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  char out[37];
  snprintf(out, sizeof(out),
           "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
           bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
           bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]);
  return String(out);
}

bool validUuid(const String &value) {
  if (value.length() != 36) return false;
  for (size_t i = 0; i < value.length(); ++i) {
    const char c = value[i];
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (c != '-') return false;
    } else if (!isxdigit(static_cast<unsigned char>(c))) {
      return false;
    }
  }
  return true;
}

String isoTime() {
  const time_t epoch = time(nullptr);
  if (epoch < 1600000000) return String("uptime-ms:") + String(millis());
  struct tm utc;
  gmtime_r(&epoch, &utc);
  char value[25];
  strftime(value, sizeof(value), "%Y-%m-%dT%H:%M:%SZ", &utc);
  return String(value);
}

bool synchronizeClock(double hostTime) {
  if (!(hostTime >= 1600000000.0) || hostTime > 4102444800.0) {
    clockSynchronized = false;
    return false;
  }
  struct timeval tv;
  tv.tv_sec = static_cast<time_t>(hostTime);
  tv.tv_usec = static_cast<suseconds_t>((hostTime - tv.tv_sec) * 1000000.0);
  if (settimeofday(&tv, nullptr) != 0 || time(nullptr) < 1600000000) {
    clockSynchronized = false;
    return false;
  }
  clockSynchronized = true;
  lastClockSyncAt = millis();
  return true;
}

void initializeState(JsonDocument &target, uint32_t seq = 0) {
  target.clear();
  JsonObject st = target.to<JsonObject>();
  st["schema_version"] = SCHEMA_VERSION;
  st["layout_id"] = LAYOUT_ID;
  st["run_id"] = makeUuid();
  st["seq"] = seq;
  st["next_car"] = 1;
  JsonObject slots = st["slots"].to<JsonObject>();
  for (const char *slot : SLOT_NAMES) slots[slot] = nullptr;
  st["cars"].to<JsonObject>();
  st["pending"].to<JsonArray>();
  // Cars whose slot switch is now OFF, awaiting a real OUT_A arrival.
  st["departed"].to<JsonArray>();
  JsonObject entry = st["entry"].to<JsonObject>();
  entry["state"] = "CLOSED"; entry["car"] = nullptr; entry["A"] = false; entry["B"] = false; entry["passed"] = false;
  JsonObject exitGate = st["exit"].to<JsonObject>();
  exitGate["state"] = "CLOSED"; exitGate["car"] = nullptr;
  exitGate["A"] = false; exitGate["B"] = false; exitGate["passed"] = false;
  st["sensor_faults"].to<JsonArray>();
  st["network_online"] = true;
  st["last_denied"] = nullptr;
  st["denied_count"] = 0;
  st["entered"] = 0;
  st["exited"] = 0;
}

bool containsFault(JsonDocument &st, const String &sensor) {
  for (JsonVariant value : st["sensor_faults"].as<JsonArray>()) {
    if (value.as<String>() == sensor) return true;
  }
  return false;
}

int occupiedCount(JsonDocument &st) {
  int count = 0;
  JsonObject slots = st["slots"].as<JsonObject>();
  for (const char *slot : SLOT_NAMES) if (!slots[slot].isNull()) ++count;
  return count;
}

int availableCount(JsonDocument &st) {
  JsonArray pending = st["pending"].as<JsonArray>();
  const bool entryReserved = !st["entry"]["car"].isNull();
  return SLOT_COUNT - occupiedCount(st) - static_cast<int>(pending.size()) - (entryReserved ? 1 : 0);
}

void setResult(JsonDocument &target, const char *action, bool accepted, const String &description) {
  target.clear();
  JsonObject result = target.to<JsonObject>();
  result["action"] = String(action);
  result["accepted"] = accepted;
  result["description"] = description;
}

bool basicStateValid(JsonDocument &st) {
  if (st["schema_version"].as<int>() != SCHEMA_VERSION ||
      st["layout_id"].as<String>() != LAYOUT_ID ||
      !validUuid(st["run_id"].as<String>()) || st["seq"].isNull() ||
      !st["slots"].is<JsonObject>() || !st["cars"].is<JsonObject>() ||
      !st["pending"].is<JsonArray>() || !st["departed"].is<JsonArray>() ||
      !st["sensor_faults"].is<JsonArray>()) return false;
  JsonObject slots = st["slots"].as<JsonObject>();
  JsonObject cars = st["cars"].as<JsonObject>();
  for (const char *slot : SLOT_NAMES) {
    if (slots[slot].isUnbound()) return false;
    if (!slots[slot].isNull()) {
      const String cid = slots[slot].as<String>();
      if (cars[cid].isUnbound() || cars[cid]["status"].as<String>() != "PARKED" ||
          cars[cid]["slot"].as<String>() != slot) return false;
    }
  }
  for (const char *gateName : {"entry", "exit"}) {
    if (!st[gateName].is<JsonObject>() || !st[gateName]["state"].is<const char *>() ||
        !st[gateName]["A"].is<bool>() || !st[gateName]["B"].is<bool>() ||
        !st[gateName]["passed"].is<bool>() ||
        (st[gateName]["A"].as<bool>() && st[gateName]["B"].as<bool>())) return false;
    const bool closed = st[gateName]["state"].as<String>() == "CLOSED";
    if (closed != st[gateName]["car"].isNull() ||
        (closed && st[gateName]["passed"].as<bool>())) return false;
  }
  return availableCount(st) >= 0;
}

JsonDocument makeSnapshot(JsonDocument &st) {
  JsonDocument snap;
  snap["schema_version"] = SCHEMA_VERSION;
  snap["layout_id"] = LAYOUT_ID;
  snap["device_id"] = DEVICE_ID;
  snap["run_id"] = st["run_id"];
  snap["seq"] = st["seq"];
  snap["generated_at"] = isoTime();
  snap["mode"] = "WOKWI_SIMULATED_DEVICE";
  if (virtualMode && st["demo"].is<JsonObject>()) snap["demo"].set(st["demo"]);
  snap["slots"].set(st["slots"]);
  snap["entry"].set(st["entry"]);
  snap["exit"].set(st["exit"]);
  snap["pending"].set(st["pending"]);
  snap["departed"].set(st["departed"]);
  snap["cars"].set(st["cars"]);
  snap["network_online"] = st["network_online"];
  snap["sensor_faults"].set(st["sensor_faults"]);
  snap["entered"] = st["entered"];
  snap["exited"] = st["exited"];
  snap["denied_count"] = st["denied_count"];
  snap["last_denied"].set(st["last_denied"]);

  JsonObject sensors = snap["sensors"].to<JsonObject>();
  JsonObject slots = st["slots"].as<JsonObject>();
  for (int i = 0; i < SLOT_COUNT; ++i) sensors[SLOT_SENSORS[i]] = slots[SLOT_NAMES[i]].isNull() ? 0 : 1;
  for (const char *gateName : {"entry", "exit"}) {
    const char *prefix = gateName[0] == 'e' && gateName[1] == 'n' ? "IN_" : "OUT_";
    sensors[String(prefix) + "A"] = st[gateName]["A"];
    sensors[String(prefix) + "B"] = st[gateName]["B"];
  }
  for (JsonVariant fault : st["sensor_faults"].as<JsonArray>()) sensors[fault.as<String>()] = nullptr;

  const int occupied = occupiedCount(st);
  const int reserved = static_cast<int>(st["pending"].as<JsonArray>().size()) +
                       (st["entry"]["car"].isNull() ? 0 : 1);
  const int freeCount = SLOT_COUNT - occupied;
  JsonObject counts = snap["counts"].to<JsonObject>();
  counts["capacity"] = SLOT_COUNT;
  counts["occupied"] = occupied;
  counts["physically_free"] = freeCount;
  counts["reserved"] = reserved;
  counts["available"] = freeCount - reserved;
  counts["admittable"] = st["sensor_faults"].as<JsonArray>().size() == 0 ? freeCount - reserved : 0;
  return snap;
}

bool persistBundle(JsonDocument &nextState, JsonDocument &nextResult, JsonDocument &nextReceipts) {
  JsonDocument bundle;
  bundle["state"].set(nextState);
  bundle["result"].set(nextResult);
  bundle["receipts"].set(nextReceipts);
  String encoded;
  serializeJson(bundle, encoded);
  if (encoded.length() > 12000) return false;
  return preferences.putString("bundle", encoded) > 0;
}

void createBootResultIfNeeded() {
  if (!resultDoc.is<JsonObject>() ||
      resultDoc["seq"].as<uint32_t>() != stateDoc["seq"].as<uint32_t>() ||
      resultDoc["run_id"].as<String>() != stateDoc["run_id"].as<String>()) {
    setResult(resultDoc, "boot", true, "Wokwi ESP32 state restored");
    resultDoc["seq"] = stateDoc["seq"];
    resultDoc["run_id"] = stateDoc["run_id"];
  }
}

bool loadPersistentState() {
  const String encoded = preferences.getString("bundle", "");
  if (!encoded.length()) {
    initializeState(stateDoc);
    resultDoc.clear();
    receiptsDoc.to<JsonArray>();
    createBootResultIfNeeded();
    return persistBundle(stateDoc, resultDoc, receiptsDoc);
  }
  JsonDocument bundle;
  if (deserializeJson(bundle, encoded) || !bundle["state"].is<JsonObject>() ||
      !bundle["result"].is<JsonObject>() || !bundle["receipts"].is<JsonArray>()) return false;
  stateDoc.set(bundle["state"]);
  resultDoc.set(bundle["result"]);
  receiptsDoc.set(bundle["receipts"]);
  // Upgrade persisted Wokwi-only workflow metadata without discarding cars,
  // assignments, run_id or sequence. Previous images had no phase/departure data.
  if (!stateDoc["departed"].is<JsonArray>()) stateDoc["departed"].to<JsonArray>();
  for (const char *gate : {"entry", "exit"}) {
    if (!stateDoc[gate]["passed"].is<bool>()) stateDoc[gate]["passed"] = false;
  }
  if (!basicStateValid(stateDoc)) return false;
  createBootResultIfNeeded();
  return true;
}

void sendFrame(JsonDocument &frame) {
  serializeJson(frame, Serial);
  Serial.write('\n');
}

void sendHello() {
  JsonDocument frame;
  frame["message_type"] = "hello";
  frame["version"] = 1;
  frame["device_id"] = DEVICE_ID;
  frame["boot_id"] = bootId;
  frame["run_id"] = stateDoc["run_id"];
  frame["seq"] = stateDoc["seq"];
  frame["timestamp"] = isoTime();
  frame["device_time_unix"] = static_cast<double>(time(nullptr));
  frame["device_uptime_ms"] = millis();
  frame["clock_synced"] = clockSynchronized;
  JsonObject payload = frame["payload"].to<JsonObject>();
  payload["schema_version"] = SCHEMA_VERSION;
  payload["layout_id"] = LAYOUT_ID;
  payload["protocol"] = "jsonl-v1";
  sendFrame(frame);
}

void sendReport(const char *messageType) {
  if (activeSession.length() != 36) return;
  createBootResultIfNeeded();
  JsonDocument frame;
  frame["message_type"] = messageType;
  frame["version"] = 1;
  frame["device_id"] = DEVICE_ID;
  frame["session_id"] = activeSession;
  frame["run_id"] = stateDoc["run_id"];
  frame["seq"] = stateDoc["seq"];
  frame["timestamp"] = isoTime();
  frame["device_time_unix"] = static_cast<double>(time(nullptr));
  frame["device_uptime_ms"] = millis();
  frame["clock_synced"] = clockSynchronized;
  if (clockSynchronized) frame["clock_sync_age_ms"] = millis() - lastClockSyncAt;
  JsonObject payload = frame["payload"].to<JsonObject>();
  JsonDocument snapshot = makeSnapshot(stateDoc);
  payload["snapshot"].set(snapshot);
  payload["result"].set(resultDoc);
  sendFrame(frame);
}

void sendAck(const String &commandId, const char *status, const String &reason = "",
             bool storageError = false, const String &runId = "", int seq = -1,
             const char *diagnosticCode = nullptr, double issuedAt = 0.0,
             double expiresAt = 0.0, double observedTime = 0.0) {
  JsonDocument frame;
  frame["message_type"] = "ack";
  frame["version"] = 1;
  frame["device_id"] = DEVICE_ID;
  frame["session_id"] = activeSession;
  frame["command_id"] = commandId;
  frame["status"] = status;
  frame["run_id"] = runId.length() ? runId : stateDoc["run_id"].as<String>();
  frame["seq"] = seq >= 0 ? seq : stateDoc["seq"].as<int>();
  if (reason.length()) frame["reason"] = reason;
  if (storageError) frame["storage_error"] = true;
  frame["device_time_unix"] = static_cast<double>(time(nullptr));
  frame["device_uptime_ms"] = millis();
  frame["clock_synced"] = clockSynchronized;
  if (clockSynchronized) frame["clock_sync_age_ms"] = millis() - lastClockSyncAt;
  if (diagnosticCode) {
    frame["diagnostic_code"] = diagnosticCode;
    frame["issued_at"] = issuedAt;
    frame["expires"] = expiresAt;
    frame["observed_device_time_unix"] = observedTime;
  }
  if (strcmp(status, "executed") == 0) displayController.commandExecuted();
  else if (strcmp(status, "duplicate") == 0) displayController.commandDuplicate();
  else if (strcmp(status, "rejected") == 0) {
    displayController.commandRejected(reason, diagnosticCode);
  }
  frame["timestamp"] = isoTime();
  sendFrame(frame);
}

void sendError(const String &reason, const String &commandId = "", const String &sessionId = "") {
  JsonDocument frame;
  frame["message_type"] = "error";
  frame["version"] = 1;
  frame["device_id"] = DEVICE_ID;
  frame["session_id"] = sessionId;
  if (commandId.length()) frame["command_id"] = commandId;
  frame["reason"] = reason;
  if (commandId.length()) displayController.commandRejected(reason);
  frame["timestamp"] = isoTime();
  sendFrame(frame);
}

int findSlot(const String &slot) {
  for (int i = 0; i < SLOT_COUNT; ++i) if (slot == SLOT_NAMES[i]) return i;
  return -1;
}

bool addSensorFault(JsonDocument &st, const String &sensor) {
  for (JsonVariant value : st["sensor_faults"].as<JsonArray>()) {
    if (value.as<String>() == sensor) return false;
  }
  st["sensor_faults"].as<JsonArray>().add(sensor);
  return true;
}

bool removeSensorFault(JsonDocument &st, const String &sensor) {
  JsonArray faults = st["sensor_faults"].as<JsonArray>();
  for (size_t i = 0; i < faults.size(); ++i) {
    if (faults[i].as<String>() == sensor) {
      faults.remove(i);
      return true;
    }
  }
  return false;
}

bool validSensor(const String &sensor) {
  for (const char *name : SENSOR_NAMES) if (sensor == name) return true;
  return false;
}

bool applyAction(JsonDocument &st, const String &action, const String &slot,
                 const String &sensor, JsonDocument &result, String &reason) {
  setResult(result, action.c_str(), true, "");
  JsonObject entry = st["entry"].as<JsonObject>();
  JsonObject exitGate = st["exit"].as<JsonObject>();
  JsonObject cars = st["cars"].as<JsonObject>();
  JsonArray pending = st["pending"].as<JsonArray>();
  String cid;

  if (action == "reset") {
    const uint32_t nextSeq = st["seq"].as<uint32_t>();
    initializeState(st, nextSeq);
    result["description"] = "Khởi tạo phiên mô phỏng mới";
  } else if (action == "arrive") {
    if (!entry["car"].isNull()) { reason = "Cổng vào đang có xe chờ qua"; return false; }
    if (!entry["A"].as<bool>() || entry["B"].as<bool>()) {
      reason = "IN_A chưa phát hiện xe thật, hoặc IN_B chưa clear (gạt switch Wokwi)";
      return false;
    }
    const uint32_t nextCar = st["next_car"].as<uint32_t>();
    char carId[16];
    snprintf(carId, sizeof(carId), "CAR-%03lu", static_cast<unsigned long>(nextCar));
    cid = carId;
    st["next_car"] = nextCar + 1;
    if (st["sensor_faults"].as<JsonArray>().size() || availableCount(st) <= 0) {
      const String why = st["sensor_faults"].as<JsonArray>().size() ? "SENSOR_UNCERTAIN" : "PARKING_FULL";
      JsonObject car = cars[cid].to<JsonObject>();
      car["status"] = "DENIED"; car["slot"] = nullptr;
      st["denied_count"] = st["denied_count"].as<int>() + 1;
      JsonObject denial = st["last_denied"].to<JsonObject>();
      denial["car"] = cid; denial["reason"] = why; denial["at"] = isoTime();
      result["accepted"] = false; result["car"] = cid; result["reason"] = why;
      result["description"] = why == "PARKING_FULL" ?
          "Từ chối xe: không còn sức chứa" : "Từ chối xe: cảm biến không tin cậy";
    } else {
      JsonObject car = cars[cid].to<JsonObject>();
      car["status"] = "ENTRY_PENDING"; car["slot"] = nullptr;
      // Device owns actuation only. Switch GPIO owns the beam values.
      entry["state"] = "OPEN"; entry["car"] = cid; entry["passed"] = false;
      result["car"] = cid; result["description"] = cid + " đã có tại IN_A, giữ chỗ, mở barie vào";
    }
  } else if (action == "cross_entry") {
    if (entry["car"].isNull() || entry["passed"].as<bool>() ||
        entry["A"].as<bool>() || !entry["B"].as<bool>()) {
      reason = "Cần IN_A=OFF và IN_B=ON từ Wokwi để xác nhận xe qua cổng"; return false;
    }
    if (containsFault(st, "IN_A") || containsFault(st, "IN_B")) {
      reason = "Cảm biến cổng vào không tin cậy, giữ barie ở trạng thái mở"; return false;
    }
    cid = entry["car"].as<String>();
    entry["passed"] = true;  // Business phase; never manufacture a GPIO edge.
    result["car"] = cid; result["description"] = cid + " đã đi qua IN_B; gạt IN_B OFF trước khi đóng";
  } else if (action == "clear_entry") {
    if (entry["car"].isNull() || !entry["passed"].as<bool>() ||
        entry["A"].as<bool>() || entry["B"].as<bool>()) {
      reason = "Chưa qua IN_B hoặc IN_A/IN_B chưa đều OFF"; return false;
    }
    if (containsFault(st, "IN_A") || containsFault(st, "IN_B")) {
      reason = "Cảm biến cổng vào lỗi: giữ barie mở"; return false;
    }
    cid = entry["car"].as<String>();
    cars[cid]["status"] = "ADMITTED";
    cars[cid]["slot"] = nullptr;
    pending.add(cid);
    entry["state"] = "CLOSED"; entry["car"] = nullptr; entry["passed"] = false;
    st["entered"] = st["entered"].as<int>() + 1;
    result["car"] = cid; result["description"] = cid + " qua cổng, đóng barie sau khi vùng cổng clear";
  } else if (action == "park") {
    reason = "Wokwi mode: gạt switch ô đỗ ON để tạo telemetry, không ghi cảm biến từ Dashboard";
    return false;
  } else if (action == "leave") {
    if (findSlot(slot) < 0) { reason = "Chọn một ô hợp lệ"; return false; }
    if (!exitGate["car"].isNull()) { reason = "Cổng ra đang xử lý một xe khác"; return false; }
    if (!exitGate["A"].as<bool>() || exitGate["B"].as<bool>()) {
      reason = "Cần OUT_A=ON và OUT_B=OFF trước khi mở barie ra"; return false;
    }
    if (containsFault(st, String("IR_") + slot) ||
        containsFault(st, "OUT_A") || containsFault(st, "OUT_B")) {
      reason = "Cảm biến cổng ra hoặc ô đỗ không tin cậy"; return false;
    }
    // A car may be released only AFTER the actual IR switch has been turned
    // OFF; otherwise a Dashboard command would fabricate an empty slot.
    JsonArray departed = st["departed"].as<JsonArray>();
    int departureIndex = -1;
    for (int i = static_cast<int>(departed.size()) - 1; i >= 0; --i) {
      if (departed[i]["slot"].as<String>() == slot) { departureIndex = i; break; }
    }
    if (departureIndex < 0) {
      reason = "Gạt switch " + slot + " OFF trên Wokwi trước khi cho xe ra"; return false;
    }
    cid = departed[departureIndex]["car"].as<String>();
    if (cars[cid]["status"].as<String>() != "WAIT_EXIT") {
      reason = "Xe đã rời chỗ không còn hợp lệ để mở cổng ra"; return false;
    }
    departed.remove(static_cast<size_t>(departureIndex));
    cars[cid]["status"] = "EXITING"; cars[cid]["slot"] = nullptr;
    exitGate["state"] = "OPEN"; exitGate["car"] = cid; exitGate["passed"] = false;
    result["car"] = cid; result["slot"] = slot;
    result["description"] = cid + " đã rời " + slot + ", OUT_A phát hiện; mở barie ra";
  } else if (action == "cross_exit") {
    if (exitGate["car"].isNull() || exitGate["passed"].as<bool>() ||
        exitGate["A"].as<bool>() || !exitGate["B"].as<bool>()) {
      reason = "Cần OUT_A=OFF và OUT_B=ON từ Wokwi để xác nhận xe qua cổng ra"; return false;
    }
    if (containsFault(st, "OUT_A") || containsFault(st, "OUT_B")) {
      reason = "Cảm biến cổng ra không tin cậy"; return false;
    }
    cid = exitGate["car"].as<String>();
    exitGate["passed"] = true;
    result["car"] = cid; result["description"] = cid + " đã đi qua OUT_B; gạt OUT_B OFF trước khi đóng";
  } else if (action == "clear_exit") {
    if (exitGate["car"].isNull() || !exitGate["passed"].as<bool>() ||
        exitGate["A"].as<bool>() || exitGate["B"].as<bool>()) {
      reason = "Chưa qua OUT_B hoặc OUT_A/OUT_B chưa đều OFF"; return false;
    }
    if (containsFault(st, "OUT_A") || containsFault(st, "OUT_B")) {
      reason = "Cảm biến cổng ra lỗi: giữ barie mở"; return false;
    }
    cid = exitGate["car"].as<String>();
    cars[cid]["status"] = "EXITED"; cars[cid]["slot"] = nullptr;
    exitGate["state"] = "CLOSED"; exitGate["car"] = nullptr; exitGate["passed"] = false;
    st["exited"] = st["exited"].as<int>() + 1;
    result["car"] = cid; result["description"] = cid + " đã rời bãi, đóng barie ra";
  } else if (action == "sensor_fault") {
    if (!validSensor(sensor)) { reason = "Tên cảm biến không hợp lệ"; return false; }
    if (!addSensorFault(st, sensor)) { reason = sensor + " đã ở trạng thái lỗi"; return false; }
    result["sensor"] = sensor; result["description"] = "Cảm biến " + sensor + " không rõ trạng thái, khóa nhận xe mới";
  } else if (action == "sensor_restore") {
    if (!validSensor(sensor)) { reason = "Tên cảm biến không hợp lệ"; return false; }
    if (!removeSensorFault(st, sensor)) { reason = sensor + " không bị lỗi"; return false; }
    result["sensor"] = sensor; result["description"] = "Khôi phục cảm biến " + sensor;
  } else {
    reason = "Lệnh không hỗ trợ trên Wokwi serial"; return false;
  }
  st["seq"] = st["seq"].as<uint32_t>() + 1;
  result["seq"] = st["seq"];
  result["run_id"] = st["run_id"];
  return basicStateValid(st);
}

bool applyObservation(JsonDocument &st, const String &sensor, bool active, JsonDocument &result) {
  if (!validSensor(sensor) || containsFault(st, sensor)) return false;
  if (sensor.startsWith("IR_")) {
    const String slot = sensor.substring(3);
    if (findSlot(slot) < 0) return false;
    const bool occupied = !st["slots"][slot].isNull();
    if (occupied == active) return false;
    if (active) {
      JsonArray pending = st["pending"].as<JsonArray>();
      // A pending car already holds its reservation: consuming it must work
      // even if availableCount() is 0 (e.g. last physical slot is reserved).
      if (!pending.size() && availableCount(st) <= 0) return false;
      String cid;
      if (pending.size()) {
        cid = pending[0].as<String>();
        pending.remove(0);
      } else {
        const uint32_t n = st["next_car"].as<uint32_t>();
        char id[16];
        snprintf(id, sizeof(id), "CAR-%03lu", static_cast<unsigned long>(n));
        cid = id;
        st["next_car"] = n + 1;
      }
      st["slots"][slot] = cid;
      JsonObject car = st["cars"][cid].to<JsonObject>();
      car["status"] = "PARKED"; car["slot"] = slot;
      setResult(result, "sensor_presence", true, sensor + " phát hiện xe tại " + slot);
      result["sensor"] = sensor; result["active"] = true; result["slot"] = slot; result["car"] = cid;
    } else {
      const String cid = st["slots"][slot].as<String>();
      st["slots"][slot] = nullptr;
      // Never clear the IR electrically via a command. The physical OFF edge
      // releases the slot and stages the car for an optional EXIT flow.
      st["cars"][cid]["status"] = "WAIT_EXIT";
      st["cars"][cid]["slot"] = nullptr;
      st["cars"][cid]["departed_slot"] = slot;
      JsonArray departed = st["departed"].as<JsonArray>();
      if (departed.size() >= MAX_DEPARTED) {
        const String oldCar = departed[0]["car"].as<String>();
        st["cars"][oldCar]["status"] = "SENSOR_CLEARED";
        departed.remove(0);
      }
      JsonObject departure = departed.add<JsonObject>();
      departure["car"] = cid;
      departure["slot"] = slot;
      setResult(result, "sensor_presence", true, sensor + " không còn phát hiện xe tại " + slot);
      result["sensor"] = sensor; result["active"] = false; result["slot"] = slot; result["car"] = cid;
    }
  } else {
    const bool entrySensor = sensor.startsWith("IN_");
    const String gateName = entrySensor ? "entry" : "exit";
    const String beam = sensor.endsWith("_A") ? "A" : "B";
    const String other = beam == "A" ? "B" : "A";
    if (st[gateName][beam].as<bool>() == active) return false;
    if (active && st[gateName][other].as<bool>()) return false;
    st[gateName][beam] = active;
    setResult(result, "gate_sensor", true, sensor + "=" + String(active ? "1" : "0"));
    result["sensor"] = sensor; result["active"] = active;
    result["gate"] = gateName; result["beam"] = beam;
  }
  st["seq"] = st["seq"].as<uint32_t>() + 1;
  result["seq"] = st["seq"];
  result["run_id"] = st["run_id"];
  return basicStateValid(st);
}

String commandFingerprint(JsonDocument &frame) {
  const String action = frame["payload"]["action"].as<String>();
  const String slot = frame["payload"]["slot"].as<String>();
  const String sensor = frame["payload"]["sensor"].as<String>();
  return activeSession + "|" + frame["run_id"].as<String>() + "|" +
         String(frame["seq"].as<uint32_t>()) + "|" + action + "|" + slot + "|" + sensor;
}

#include "VirtualDemo.h"

void handleCommand(JsonDocument &frame) {
  const String commandId = frame["command_id"].as<String>();
  const String sessionId = frame["session_id"].as<String>();
  if (!validUuid(commandId) || !validUuid(sessionId)) {
    sendError("Invalid command/session UUID", commandId, sessionId);
    return;
  }
  if (sessionId != activeSession) {
    sendError("STALE_SESSION", commandId, sessionId);
    return;
  }
  const String runId = frame["run_id"].as<String>();
  const uint32_t seq = frame["seq"].as<uint32_t>();
  const String fingerprint = commandFingerprint(frame);
  JsonArray receipts = receiptsDoc.as<JsonArray>();
  for (JsonObject receipt : receipts) {
    if (receipt["command_id"].as<String>() != commandId) continue;
    if (receipt["fingerprint"].as<String>() != fingerprint) {
      sendAck(commandId, "rejected", "COMMAND_ID_CONFLICT");
      return;
    }
    sendAck(commandId, "duplicate", "", false, receipt["run_id"].as<String>(),
            receipt["seq"].as<int>());
    return;
  }
  if (runId != stateDoc["run_id"].as<String>()) {
    sendAck(commandId, "rejected", "STALE_RUN");
    return;
  }
  if (seq != stateDoc["seq"].as<uint32_t>()) {
    sendAck(commandId, "rejected", "STALE_SEQUENCE");
    return;
  }
  const double issuedAt = frame["issued_at"] | 0.0;
  const double expires = frame["expires"] | 0.0;
  const double currentTime = static_cast<double>(time(nullptr));
  const double ttl = expires - issuedAt;
  const char *clockDiagnostic = nullptr;
  if (!clockSynchronized || currentTime < 1600000000) {
    clockDiagnostic = "CLOCK_UNAVAILABLE";
  } else if (issuedAt < 1600000000 || expires <= issuedAt || ttl > 30.0) {
    clockDiagnostic = "INVALID_TTL";
  } else if (expires <= currentTime) {
    clockDiagnostic = "COMMAND_EXPIRED";
  } else if (expires - currentTime > 30.0) {
    clockDiagnostic = "CLOCK_SKEW";
  }
  if (clockDiagnostic) {
    sendAck(commandId, "rejected", "COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE", false, "", -1,
            clockDiagnostic, issuedAt, expires, currentTime);
    return;
  }
  if (!frame["payload"].is<JsonObject>()) {
    sendAck(commandId, "rejected", "INVALID_PAYLOAD");
    return;
  }
  const String action = frame["payload"]["action"].as<String>();
  const String slot = frame["payload"]["slot"].as<String>();
  const String sensor = frame["payload"]["sensor"].as<String>();
  if (virtualMode) {
    if (slot.length() && !frame["payload"]["slot"].isNull()) { sendAck(commandId,"rejected","UNEXPECTED_SLOT"); return; }
    if (!frame["payload"]["sensor"].isNull()) { sendAck(commandId,"rejected","UNEXPECTED_SENSOR"); return; }
    startDemo(action, commandId, fingerprint, expires);
    return;
  }
  JsonDocument nextState;
  nextState.set(stateDoc);
  JsonDocument nextResult;
  String reason;
  if (!applyAction(nextState, action, slot, sensor, nextResult, reason)) {
    sendAck(commandId, "rejected", reason.length() ? reason : "STATE_INVARIANT_REJECTED");
    return;
  }
  displayController.commandAccepted();
  nextResult["command_id"] = commandId;
  nextResult["run_id"] = nextState["run_id"];
  nextResult["seq"] = nextState["seq"];
  JsonDocument nextReceipts;
  nextReceipts.set(receiptsDoc);
  JsonArray nextArray = nextReceipts.as<JsonArray>();
  if (nextArray.size() >= MAX_RECEIPTS) nextArray.remove(0);
  JsonObject receipt = nextArray.add<JsonObject>();
  receipt["command_id"] = commandId;
  receipt["fingerprint"] = fingerprint;
  receipt["run_id"] = nextState["run_id"];
  receipt["seq"] = nextState["seq"];
  if (!persistBundle(nextState, nextResult, nextReceipts)) {
    sendAck(commandId, "rejected", "NVS_PERSIST_FAILED", true);
    return;
  }
  stateDoc.set(nextState);
  resultDoc.set(nextResult);
  receiptsDoc.set(nextReceipts);
  entryServo.write(stateDoc["entry"]["state"].as<String>() == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  exitServo.write(stateDoc["exit"]["state"].as<String>() == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  sendReport("telemetry");
  sendAck(commandId, "executed");
}

void handleFrame(JsonDocument &frame) {
  const String kind = frame["message_type"].as<String>();
  if (frame["device_id"].as<String>() != DEVICE_ID) return;
  if (kind == "ping") {
    lastPingAt = millis();
    hasReceivedPing = true;
    const double hostTime = frame["host_time_unix"] | 0.0;
    const bool synchronized = synchronizeClock(hostTime);
    JsonDocument response;
    response["message_type"] = "pong";
    response["version"] = 1;
    response["device_id"] = DEVICE_ID;
    response["ping_id"] = frame["ping_id"];
    response["boot_id"] = bootId;
    response["run_id"] = stateDoc["run_id"];
    response["seq"] = stateDoc["seq"];
    response["timestamp"] = isoTime();
    response["host_monotonic"] = frame["host_monotonic"];
    response["device_time_unix"] = static_cast<double>(time(nullptr));
    response["device_uptime_ms"] = millis();
    response["clock_synced"] = synchronized;
    if (synchronized) response["clock_sync_age_ms"] = millis() - lastClockSyncAt;
    if (activeSession.length()) response["session_id"] = activeSession;
    // Read-only pin evidence on the existing PONG: no second serial client or new frame type.
    // The GPIO level, debounced level and committed FSM state can now be compared.
    if (!virtualMode) {
    JsonObject gpioRaw = response["gpio_raw"].to<JsonObject>();
    JsonObject gpioDebounced = response["gpio_debounced"].to<JsonObject>();
    for (int i = 0; i < SENSOR_COUNT; ++i) {
      gpioRaw[SENSOR_NAMES[i]] = digitalRead(SENSOR_PINS[i]) == HIGH ? 1 : 0;
      gpioDebounced[SENSOR_NAMES[i]] = stableInputs[i];
    }
    }
    response["input_provider"] = virtualMode ? "virtual" : "gpio";
    response["input_baseline_ready"] = inputBaselineReady;
    response["storage_fault"] = storageFault;
    JsonObject oledHealth = response["oled"].to<JsonObject>();
    oledHealth["ready"] = displayController.ready();
    oledHealth["i2c_found"] = displayController.i2cDeviceFound();
    oledHealth["last_probe_ms"] = displayController.lastProbeMs();
    sendFrame(response);
    sendHello();
    return;
  }
  if (kind == "session_start") {
    const String sessionId = frame["session_id"].as<String>();
    const double hostTime = frame["host_time_unix"] | 0.0;
    if (!validUuid(sessionId) || hostTime < 1600000000 || storageFault) {
      sendError(storageFault ? "NVS_STATE_INVALID" : "INVALID_SESSION_OR_HOST_TIME",
                "", sessionId);
      return;
    }
    if (!synchronizeClock(hostTime)) {
      sendError("CLOCK_SYNC_FAILED", "", sessionId);
      return;
    }
    if (virtualMode && activeSession != sessionId && demoSession.length()) failDemo("SESSION_CHANGED");
    activeSession = sessionId;
    createBootResultIfNeeded();
    sendReport("session_ready");
    nextTelemetryAt = millis() + 1500;
    return;
  }
  if (kind == "command") {
    if (storageFault) {
      sendAck(frame["command_id"].as<String>(), "rejected", "NVS_STATE_INVALID", true);
      return;
    }
    handleCommand(frame);
  }
}

int expectedSensorValue(JsonDocument &st, const String &sensor) {
  if (sensor.startsWith("IR_")) return st["slots"][sensor.substring(3)].isNull() ? 0 : 1;
  if (sensor == "IN_A") return st["entry"]["A"].as<bool>() ? 1 : 0;
  if (sensor == "IN_B") return st["entry"]["B"].as<bool>() ? 1 : 0;
  if (sensor == "OUT_A") return st["exit"]["A"].as<bool>() ? 1 : 0;
  if (sensor == "OUT_B") return st["exit"]["B"].as<bool>() ? 1 : 0;
  return 0;
}

int commitObservation(int index, bool active) {
  const String sensor = SENSOR_NAMES[index];
  JsonDocument candidate;
  candidate.set(stateDoc);
  JsonDocument nextResult;
  if (!applyObservation(candidate, sensor, active, nextResult)) return 0;
  JsonDocument nextReceipts;
  nextReceipts.set(receiptsDoc);
  if (!persistBundle(candidate, nextResult, nextReceipts)) return -1;
  stateDoc.set(candidate);
  resultDoc.set(nextResult);
  receiptsDoc.set(nextReceipts);
  if (activeSession.length()) sendReport("telemetry");
  return 1;
}

void startInputSampling() {
  const unsigned long nowMs = millis();
  inputBaselineReady = false;
  for (int i = 0; i < SENSOR_COUNT; ++i) {
    stableInputs[i] = -1;  // Do not assume switches are OFF on reboot.
    candidateInputs[i] = digitalRead(SENSOR_PINS[i]) == HIGH ? 1 : 0;
    inputChangedAt[i] = nowMs;
    lastInputReconcileAt[i] = 0;
  }
}

void updateInputs() {
  const unsigned long nowMs = millis();
  bool allStable = true;
  for (int i = 0; i < SENSOR_COUNT; ++i) {
    const int raw = digitalRead(SENSOR_PINS[i]) == HIGH ? 1 : 0;
    if (raw != candidateInputs[i]) {
      candidateInputs[i] = raw;
      inputChangedAt[i] = nowMs;
    }
    // Initial boot is not a zero/OFF event. All ten inputs must be sampled
    // with the same debounce contract as a user-triggered transition.
    if (nowMs - inputChangedAt[i] >= INPUT_DEBOUNCE_MS &&
        stableInputs[i] != candidateInputs[i]) {
      stableInputs[i] = candidateInputs[i];
    }
    if (stableInputs[i] < 0) allStable = false;
  }
  if (!allStable) return;
  inputBaselineReady = true;

  // The Wokwi switches own physical state. Persisted NVS is the history, not
  // a second sensor input. LOW first avoids A/B transient conflicts.
  for (int level = 0; level <= 1; ++level) {
    for (int i = 0; i < SENSOR_COUNT; ++i) {
      if (stableInputs[i] != level ||
          expectedSensorValue(stateDoc, SENSOR_NAMES[i]) == level ||
          nowMs - lastInputReconcileAt[i] < INPUT_RECONCILE_RETRY_MS) continue;
      lastInputReconcileAt[i] = nowMs;
      const int result = commitObservation(i, level == 1);
      if (result < 0) {
        storageFault = true;
        sendError("NVS_PERSIST_FAILED");
        return;
      }
      // Rejected observations must stay rejected (e.g. both gate beams ON).
      // A later switch/state change can make the guard pass.
    }
  }
}

void setup() {
  Serial.begin(115200);
  const bool displayReady = displayController.begin();
  if (!virtualMode) {
    for (int pin : SENSOR_PINS) pinMode(pin, INPUT);
    startInputSampling();
  }
  preferences.begin("parking-v3", false);
  bootId = makeUuid();
  storageFault = !loadPersistentState();
  if (storageFault) {
    stateDoc.clear();
    initializeState(stateDoc);
    setResult(resultDoc, "boot", false, "NVS state invalid; command processing disabled");
    resultDoc["seq"] = stateDoc["seq"];
    resultDoc["run_id"] = stateDoc["run_id"];
  }
  // Never commit a boot-time GPIO sample before the debounce window passes.
  // loop()/updateInputs() will reconcile NVS with actual switch positions.
  entryServo.setPeriodHertz(50);
  exitServo.setPeriodHertz(50);
  entryServo.attach(ENTRY_SERVO_PIN);
  exitServo.attach(EXIT_SERVO_PIN);
  entryServo.write(stateDoc["entry"]["state"].as<String>() == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  exitServo.write(stateDoc["exit"]["state"].as<String>() == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  if (virtualMode && !storageFault) restoreDemo();
  nextHelloAt = millis();
  if (!displayReady) {
    sendError(displayController.i2cDeviceFound() ? "OLED_INIT_FAILED" : "OLED_I2C_NOT_FOUND");
  }
}

void loop() {
  static String line;
  while (Serial.available()) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      JsonDocument frame;
      const DeserializationError error = deserializeJson(frame, line);
      if (error || !frame.is<JsonObject>()) sendError("INVALID_JSONL_FRAME");
      else handleFrame(frame);
      line = "";
    } else if (line.length() < MAX_FRAME_BYTES) {
      if (c != '\r') line += c;
    } else {
      line = "";
      sendError("FRAME_TOO_LARGE");
    }
  }

  if (!activeSession.length() && millis() >= nextHelloAt) {
    sendHello();
    nextHelloAt = millis() + 1000;
  }
  if (!storageFault) {
    if (virtualMode) tickDemo(); else updateInputs();
  }
  if (activeSession.length() && millis() >= nextTelemetryAt) {
    sendReport("telemetry");
    nextTelemetryAt = millis() + 1500;
  }
  const unsigned long nowMs = millis();
  const bool online = hasReceivedPing && nowMs - lastPingAt < SERIAL_ONLINE_TIMEOUT_MS;
  const bool sessionSynced = activeSession.length() == 36 && online && clockSynchronized;
  displayController.ensureReady(nowMs);
  displayController.update(stateDoc, stableInputs, inputBaselineReady, storageFault,
                           online, sessionSynced, nowMs);
}
