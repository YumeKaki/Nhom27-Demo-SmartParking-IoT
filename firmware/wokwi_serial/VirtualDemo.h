#pragma once
// A tick advances one virtual input or one existing parking FSM action.
// Cursor, parking state and the command receipt share the same NVS transaction.
String demoSession;
double demoExpires = 0;
uint32_t demoDue = 0;

struct DemoStep { const char *name; int level; }; // -1 selects a business action
const DemoStep entrySteps[] = {
  {"IN_A",1},{"arrive",-1},{"IN_A",0},{"IN_B",1},{"cross_entry",-1},
  {"IN_B",0},{"clear_entry",-1}
};
const DemoStep exitSteps[] = {
  {"IR_P2",0},{"OUT_A",1},{"leave",-1},{"OUT_A",0},{"OUT_B",1},
  {"cross_exit",-1},{"OUT_B",0},{"clear_exit",-1}
};

bool saveDemo(JsonDocument &st, JsonDocument &event, JsonDocument &receipts) {
  if (!basicStateValid(st) || !persistBundle(st,event,receipts)) {
    storageFault = true;
    sendError("NVS_PERSIST_FAILED");
    return false;
  }
  stateDoc.set(st);
  resultDoc.set(event);
  receiptsDoc.set(receipts);
  entryServo.write(st["entry"]["state"] == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  exitServo.write(st["exit"]["state"] == "OPEN" ? SERVO_OPEN : SERVO_CLOSED);
  sendReport("telemetry");
  return true;
}

void demoEvent(JsonDocument &st, JsonDocument &event, const String &action,
               const String &id, const String &detail, bool ok) {
  setResult(event,action.c_str(),ok,detail);
  event["command_id"] = id;
  st["seq"] = st["seq"].as<uint32_t>() + 1;
  event["seq"] = st["seq"];
  event["run_id"] = st["run_id"];
}

void recordDemoReceipt(JsonDocument &receipts, JsonDocument &st,
                       const String &id, const String &fingerprint) {
  JsonArray history = receipts.as<JsonArray>();
  if (history.size() >= MAX_RECEIPTS) history.remove(0);
  JsonObject row = history.add<JsonObject>();
  row["command_id"] = id;
  row["fingerprint"] = fingerprint;
  row["run_id"] = st["run_id"];
  row["seq"] = st["seq"];
}

void failDemo(const String &why) {
  JsonDocument st, event, receipts;
  st.set(stateDoc); receipts.set(receiptsDoc);
  JsonObject demo = st["demo"].as<JsonObject>();
  String id = demo["id"].as<String>();
  demo["status"] = "FAILED";
  demo["reason"] = why;
  demoEvent(st,event,demo["command"].as<String>(),id,why,false);
  if (saveDemo(st,event,receipts)) sendAck(id,"rejected",why);
  demoSession = "";
}

void restoreDemo() {
  inputBaselineReady = true;
  // Never replay an interrupted step on a new boot. Preserve the cursor for
  // an explicit new command that resumes the same scenario after validation.
  if (stateDoc["demo"]["status"] == "RUNNING") { failDemo("RESTARTED"); return; }
  if (stateDoc["demo"].is<JsonObject>()) return;
  JsonDocument st,event,receipts;
  st.set(stateDoc); receipts.set(receiptsDoc);
  st["demo"]["status"] = "IDLE";
  st["seq"] = st["seq"].as<uint32_t>() + 1;
  setResult(event,"boot",true,"Virtual input provider ready");
  event["seq"] = st["seq"]; event["run_id"] = st["run_id"];
  saveDemo(st,event,receipts);
}

void startDemo(const String &cmd, const String &id, const String &fingerprint, double expiry) {
  bool entry = cmd == "DEMO ENTRY", exit = cmd == "DEMO EXIT P2";
  bool park = cmd == "DEMO P2 ON" || cmd == "DEMO P2 OFF";
  bool status = cmd == "DEMO STATUS", reset = cmd == "DEMO RESET";
  if (!(entry || exit || park || status || reset)) {sendAck(id,"rejected","INVALID_DEMO_COMMAND");return;}
  JsonDocument st,event,receipts;
  st.set(stateDoc); receipts.set(receiptsDoc);
  JsonObject demo = st["demo"].as<JsonObject>();
  if (demo["status"] == "RUNNING") {sendAck(id,"rejected","DEMO_BUSY");return;}
  bool interrupted = demo["status"] == "FAILED" && demo["cursor"].as<int>() > 0;
  bool resume = interrupted && demo["command"] == cmd;
  if (interrupted && !resume && !status) {sendAck(id,"rejected","RESUME_INTERRUPTED_SCENARIO");return;}
  if (!resume && (entry || exit)) {
    JsonObject gate = st[entry ? "entry" : "exit"].as<JsonObject>();
    if (!gate["car"].isNull() || gate["A"].as<bool>() || gate["B"].as<bool>() ||
        st["sensor_faults"].size() || (entry && availableCount(st) <= 0) ||
        (exit && st["slots"]["P2"].isNull())) {
      sendAck(id,"rejected","GATE_OR_CAPACITY_PRECONDITION"); return;
    }
  }
  if (status || reset) {
    if (reset) {demo.clear(); demo["status"]="IDLE";}
    demoEvent(st,event,cmd,id,demo["status"].as<String>(),true);
    recordDemoReceipt(receipts,st,id,fingerprint);
    if (saveDemo(st,event,receipts)) sendAck(id,"executed");
    return;
  }
  int cursor = resume ? demo["cursor"].as<int>() : 0;
  demo.clear();
  demo["status"]="RUNNING"; demo["command"]=cmd; demo["id"]=id;
  demo["cursor"]=cursor; demo["fingerprint"]=fingerprint;
  demoEvent(st,event,cmd,id,"RUNNING",true);
  if (!saveDemo(st,event,receipts)) return;
  demoSession=activeSession; demoExpires=expiry; demoDue=millis()+150;
}

void tickDemo() {
  if (demoSession.isEmpty()) return;
  if (activeSession!=demoSession || time(nullptr)>=demoExpires ||
      millis()-lastPingAt>SERIAL_ONLINE_TIMEOUT_MS) {failDemo("DEMO_TIMEOUT_OR_DISCONNECT"); return;}
  if (static_cast<int32_t>(millis()-demoDue)<0) return;
  JsonDocument st,event,receipts;
  st.set(stateDoc); receipts.set(receiptsDoc);
  JsonObject demo=st["demo"].as<JsonObject>();
  String cmd=demo["command"].as<String>(), id=demo["id"].as<String>();
  bool entry=cmd=="DEMO ENTRY", exit=cmd=="DEMO EXIT P2";
  int cursor=demo["cursor"].as<int>();
  int count=entry ? sizeof(entrySteps)/sizeof(*entrySteps) :
            exit ? sizeof(exitSteps)/sizeof(*exitSteps) : 1;
  if (cursor<0 || cursor>=count) {failDemo("INVALID_CURSOR");return;}
  DemoStep step=entry ? entrySteps[cursor] : exit ? exitSteps[cursor] :
                DemoStep{"IR_P2", cmd=="DEMO P2 ON" ? 1 : 0};
  String reason;
  bool ok=step.level<0 ? applyAction(st,step.name,"P2","",event,reason) :
                        applyObservation(st,step.name,step.level==1,event);
  if (!ok || !event["accepted"].as<bool>()) {
    failDemo(reason.length()?reason:"SENSOR_OR_FSM_REJECTED");return;
  }
  demo["cursor"]=++cursor;
  const bool done=cursor==count;
  // Retain the exact substep and the event's existing sequence.
  event["step"]=step.name; event["action"]=cmd; event["command_id"]=id;
  if (done) {
    demo["status"]="COMPLETED";
    recordDemoReceipt(receipts,st,id,demo["fingerprint"].as<String>());
  }
  if (!saveDemo(st,event,receipts)) return;
  if (done) {demoSession=""; sendAck(id,"executed");}
  else demoDue=millis()+450;
}
