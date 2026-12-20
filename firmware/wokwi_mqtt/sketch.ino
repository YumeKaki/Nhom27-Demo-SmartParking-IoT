#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <Preferences.h>
#include <MQTT.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_system.h>
#include <time.h>
#include "DisplayController.h"
#include "UltrasonicSensors.h"
#include "deployment_ca.h"
#include "mosquitto_test_ca.h"

constexpr char DEVICE_ID[] = "ESP32-SIM-01";
constexpr char LAYOUT_ID[] = "local-six-v1";
constexpr int SCHEMA_VERSION = 3;
constexpr int SENSOR_COUNT = UltrasonicSensors::Count;
constexpr int SLOT_COUNT = UltrasonicSensors::SlotCount;
constexpr int SERVO_CLOSED = 0;
constexpr int SERVO_OPEN = 90;

const char *SLOT_NAMES[SLOT_COUNT] = {"P1","P2","P3","P4","P5","P6"};
const char *SLOT_SENSORS[SLOT_COUNT] = {"IR_P1","IR_P2","IR_P3","IR_P4","IR_P5","IR_P6"};
const char *SENSOR_NAMES[SENSOR_COUNT] = {"IR_P1","IR_P2","IR_P3","IR_P4","IR_P5","IR_P6","IN_A","IN_B","OUT_A","OUT_B"};
constexpr int ENTRY_SERVO_PIN = 25;
constexpr int EXIT_SERVO_PIN = 26;

WiFiClientSecure tls;
Client &mqttTransport=tls;
MQTTClient mqtt(4096);
Servo entryServo;
Servo exitServo;
Preferences preferences;
DisplayController display;
UltrasonicSensors ultrasonic;
JsonDocument stateDoc;
JsonDocument resultDoc;
JsonDocument receiptsDoc;

char host[254] = "p0c4518f.ala.asia-southeast1.emqxsl.com";
char mqttUser[129] = "smartparking";
char mqttPassword[257];
bool publicTestProfile = false;
const char *topicRoot = "smartparking/v2";
char commandTopic[96];
char ackTopic[96];
char reportTopic[96];
char beatTopic[96];
char statusTopic[96];
String sessionId;
String bootId;
uint32_t dialAt = 0;
uint32_t nextHeartbeatAt = 0;
uint32_t nextReportAt = 0;
int stableInputs[SENSOR_COUNT] = {-1,-1,-1,-1,-1,-1,-1,-1,-1,-1};
bool manualFaults[SENSOR_COUNT] = {};
uint16_t loggedDistance[SENSOR_COUNT] = {};
bool hasLoggedDistance[SENSOR_COUNT] = {};
bool inputBaselineReady = false;
bool entryServoOpen = false;
bool exitServoOpen = false;
char queuedCommand[2049];
size_t queuedCommandLength = 0;
bool commandQueued = false;
String pendingPublishTopic;
String pendingPublishPayload;
bool pendingPublishRetained = false;
uint16_t pendingPublishPacketId = 0;
bool pendingPublish = false;

void reconcileInputs(bool reportChanges);
void updateLocalHardware();

String makeUuid() {
  uint8_t b[16]; esp_fill_random(b,sizeof(b));
  b[6]=(b[6]&0x0f)|0x40; b[8]=(b[8]&0x3f)|0x80;
  char o[37];
  snprintf(o,sizeof(o),
    "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
    b[0],b[1],b[2],b[3],b[4],b[5],b[6],b[7],b[8],b[9],b[10],b[11],b[12],b[13],b[14],b[15]);
  return String(o);
}

bool validUuid(const String &v) {
  if(v.length()!=36)return false;
  for(int i=0;i<36;i++){
    char c=v[i];
    if(i==8||i==13||i==18||i==23){if(c!='-')return false;}
    else if(!isxdigit((unsigned char)c))return false;
  }
  return true;
}

bool readLine(char *dst,size_t cap) {
  if(cap<2)return false;
  size_t n=0;
  bool overflow=false;
  for(;;){
    while(!Serial.available()){
      updateLocalHardware();
      delay(1);
    }
    int c=Serial.read();
    if(c=='\r'||c=='\n'){
      if(c=='\r'&&Serial.peek()=='\n')Serial.read();
      dst[n]='\0';
      return n>0&&!overflow;
    }
    if(n+1<cap)dst[n++]=(char)c;
    else overflow=true;
  }
}

String isoTime() {
  time_t t=time(nullptr);
  if(t<1600000000)return String("uptime-ms:")+String(millis());
  struct tm tmv; gmtime_r(&t,&tmv);
  char b[25]; strftime(b,sizeof(b),"%Y-%m-%dT%H:%M:%SZ",&tmv);
  return String(b);
}

void initializeState(uint32_t seq=0) {
  stateDoc.clear();
  JsonObject s=stateDoc.to<JsonObject>();
  s["schema_version"]=SCHEMA_VERSION; s["layout_id"]=LAYOUT_ID;
  s["run_id"]=makeUuid(); s["seq"]=seq; s["next_car"]=1;
  JsonObject slots=s["slots"].to<JsonObject>();
  for(const char *name:SLOT_NAMES)slots[name]=nullptr;
  s["cars"].to<JsonObject>();
  s["pending"].to<JsonArray>();
  s["departed"].to<JsonArray>();
  JsonObject entry=s["entry"].to<JsonObject>();
  entry["state"]="CLOSED";entry["car"]=nullptr;entry["A"]=false;entry["B"]=false;
  JsonObject exitGate=s["exit"].to<JsonObject>();
  exitGate["state"]="CLOSED";exitGate["car"]=nullptr;exitGate["A"]=false;exitGate["B"]=false;
  s["sensor_faults"].to<JsonArray>();
  s["network_online"]=true;s["last_denied"]=nullptr;s["denied_count"]=0;s["entered"]=0;s["exited"]=0;
  resultDoc.clear();
  JsonObject r=resultDoc.to<JsonObject>();
  r["action"]="boot";r["accepted"]=true;r["description"]="Wokwi ESP32 MQTT owner boot";
  r["run_id"]=s["run_id"];r["seq"]=seq;
}

int occupiedCount() {
  int n=0; JsonObject slots=stateDoc["slots"].as<JsonObject>();
  for(const char *name:SLOT_NAMES)if(!slots[name].isNull())n++;
  return n;
}

int reservedCount() {
  int n=stateDoc["pending"].as<JsonArray>().size();
  if(!stateDoc["entry"]["car"].isNull())n++;
  return n;
}

bool fault(const String &sensor) {
  for(JsonVariant v:stateDoc["sensor_faults"].as<JsonArray>())
    if(v.as<String>()==sensor)return true;
  return false;
}

int sensorIndex(const String &sensor) {
  for(int i=0;i<SENSOR_COUNT;i++)if(sensor==SENSOR_NAMES[i])return i;
  return -1;
}

void setFault(int i,bool active) {
  JsonArray faults=stateDoc["sensor_faults"].as<JsonArray>();
  for(size_t j=0;j<faults.size();j++){
    if(faults[j].as<String>()!=SENSOR_NAMES[i])continue;
    if(!active)faults.remove(j);
    return;
  }
  if(active)faults.add(SENSOR_NAMES[i]);
}

bool gateInputs(int first,int a,int b) {
  return stableInputs[first]==a && stableInputs[first+1]==b &&
         !fault(SENSOR_NAMES[first]) && !fault(SENSOR_NAMES[first+1]);
}

void setResult(const char *action,bool accepted,const String &description) {
  resultDoc.clear(); JsonObject r=resultDoc.to<JsonObject>();
  r["action"]=action;r["accepted"]=accepted;r["description"]=description;
  r["run_id"]=stateDoc["run_id"];r["seq"]=stateDoc["seq"];
}

JsonDocument makeSnapshot() {
  JsonDocument snap;
  snap["schema_version"]=SCHEMA_VERSION;snap["layout_id"]=LAYOUT_ID;snap["device_id"]=DEVICE_ID;
  snap["run_id"]=stateDoc["run_id"];snap["seq"]=stateDoc["seq"];snap["generated_at"]=isoTime();
  snap["mode"]="WOKWI_MQTT_DEVICE";
  snap["slots"].set(stateDoc["slots"]);
  snap["entry"].set(stateDoc["entry"]);
  snap["exit"].set(stateDoc["exit"]);
  snap["pending"].set(stateDoc["pending"]);
  snap["departed"].set(stateDoc["departed"]);
  snap["cars"].set(stateDoc["cars"]);
  snap["network_online"]=mqtt.connected();
  snap["sensor_faults"].set(stateDoc["sensor_faults"]);
  snap["entered"]=stateDoc["entered"];snap["exited"]=stateDoc["exited"];
  snap["denied_count"]=stateDoc["denied_count"];snap["last_denied"].set(stateDoc["last_denied"]);
  JsonObject sensors=snap["sensors"].to<JsonObject>();JsonObject slots=stateDoc["slots"].as<JsonObject>();
  for(int i=0;i<SLOT_COUNT;i++)sensors[SLOT_SENSORS[i]]=slots[SLOT_NAMES[i]].isNull()?0:1;
  sensors["IN_A"]=stateDoc["entry"]["A"];sensors["IN_B"]=stateDoc["entry"]["B"];
  sensors["OUT_A"]=stateDoc["exit"]["A"];sensors["OUT_B"]=stateDoc["exit"]["B"];
  for(JsonVariant v:stateDoc["sensor_faults"].as<JsonArray>())sensors[v.as<String>()]=nullptr;
  int occupied=occupiedCount(),reserved=reservedCount(),freeCount=SLOT_COUNT-occupied;
  JsonObject counts=snap["counts"].to<JsonObject>();
  counts["capacity"]=SLOT_COUNT;counts["occupied"]=occupied;counts["physically_free"]=freeCount;
  counts["reserved"]=reserved;counts["available"]=freeCount-reserved;
  counts["admittable"]=stateDoc["sensor_faults"].as<JsonArray>().size()==0?freeCount-reserved:0;
  return snap;
}

bool publishQos1(const char *topic,const char *payload,bool retained) {
  if(!mqtt.connected())return false;
  if(pendingPublish) {
    const uint16_t retryPacketId=pendingPublishPacketId;
    mqtt.prepareDuplicate(retryPacketId);
    const bool retried=mqtt.publish(pendingPublishTopic.c_str(),pendingPublishPayload.c_str(),
                                    pendingPublishRetained,1);
    if(!retried) {
      Serial.printf("MQTT QoS1 retry pending packet_id=%u\n",retryPacketId);
      return false;
    }
    Serial.printf("MQTT PUBACK packet_id=%u (retried DUP)\n",retryPacketId);
    pendingPublish=false;pendingPublishTopic="";pendingPublishPayload="";pendingPublishPacketId=0;
  }
  const bool published=mqtt.publish(topic,payload,retained,1);
  const uint16_t packetId=mqtt.lastPacketID();
  if(published) {
    Serial.printf("MQTT PUBACK packet_id=%u\n",packetId);
    return true;
  }
  if(packetId!=0) {
    pendingPublishTopic=topic;pendingPublishPayload=payload;
    pendingPublishRetained=retained;pendingPublishPacketId=packetId;pendingPublish=true;
    Serial.printf("MQTT QoS1 publish pending packet_id=%u; reconnect retry uses DUP\n",packetId);
  } else Serial.println("MQTT QoS1 publish failed before packet id allocation");
  return false;
}

bool publishReport() {
  if(!inputBaselineReady || !mqtt.connected())return false;
  JsonDocument frame;
  frame["session"]=sessionId;
  frame["snapshot"].set(makeSnapshot());
  frame["result"].set(resultDoc);
  char buffer[4096];
  serializeJson(frame,buffer,sizeof(buffer));
  const bool published=publishQos1(reportTopic,buffer,true);
  if(published)Serial.printf("Telemetry published seq=%lu\n",(unsigned long)stateDoc["seq"].as<uint32_t>());
  return published;
}

bool publishAck(const String &commandId,const char *status,const String &reason="",bool storageError=false,int seq=-1,const String &runId="") {
  JsonDocument ack;
  ack["command_id"]=commandId;ack["session"]=sessionId;ack["status"]=status;
  ack["run_id"]=runId.length()?runId:stateDoc["run_id"].as<String>();
  ack["seq"]=seq>=0?seq:stateDoc["seq"];
  if(reason.length())ack["reason"]=reason;if(storageError)ack["storage_error"]=true;
  char buffer[512];serializeJson(ack,buffer,sizeof(buffer));
  return publishQos1(ackTopic,buffer,false);
}

void incrementSeq() {
  stateDoc["seq"]=stateDoc["seq"].as<uint32_t>()+1;
  resultDoc["seq"]=stateDoc["seq"];resultDoc["run_id"]=stateDoc["run_id"];
}

bool findSlot(const String &slot) {
  for(const char *name:SLOT_NAMES)if(slot==name)return true;
  return false;
}

String fingerprint(const JsonDocument &frame) {
  String slot=frame["slot"].isNull()?"":frame["slot"].as<String>();
  String sensor=frame["sensor"].isNull()?"":frame["sensor"].as<String>();
  return sessionId+"|"+frame["run_id"].as<String>()+"|"+String(frame["seq"].as<long>())+"|"+
    frame["action"].as<String>()+"|"+slot+"|"+sensor;
}

int duplicateReceipt(const JsonDocument &frame,const String &fp,String &runId,int &seq) {
  if(!receiptsDoc.is<JsonArray>())receiptsDoc.to<JsonArray>();
  for(JsonObject r:receiptsDoc.as<JsonArray>()){
    if(r["command_id"].as<String>()!=frame["command_id"].as<String>())continue;
    if(r["fingerprint"].as<String>()!=fp)return -1;
    runId=r["run_id"].as<String>();seq=r["seq"].as<int>();return 1;
  }
  return 0;
}

void rememberReceipt(const String &commandId,const String &fp) {
  if(!receiptsDoc.is<JsonArray>())receiptsDoc.to<JsonArray>();
  JsonArray a=receiptsDoc.as<JsonArray>();
  if(a.size()>=32)a.remove(0);
  JsonObject r=a.add<JsonObject>();r["command_id"]=commandId;r["fingerprint"]=fp;
  r["run_id"]=stateDoc["run_id"];r["seq"]=stateDoc["seq"];
}

bool applyCommand(const JsonDocument &frame) {
  String action=frame["action"].as<String>();
  String slot=frame["slot"].isNull()?"":frame["slot"].as<String>();
  String sensor=frame["sensor"].isNull()?"":frame["sensor"].as<String>();
  JsonObject entry=stateDoc["entry"].as<JsonObject>();
  JsonObject exitGate=stateDoc["exit"].as<JsonObject>();
  JsonObject slots=stateDoc["slots"].as<JsonObject>();
  JsonObject cars=stateDoc["cars"].as<JsonObject>();
  JsonArray pending=stateDoc["pending"].as<JsonArray>();

  if(action=="reset"){
    if(!inputBaselineReady || !gateInputs(6,0,0) || !gateInputs(8,0,0) ||
       !entry["car"].isNull() || !exitGate["car"].isNull())return false;
    uint32_t seq=stateDoc["seq"];
    initializeState(seq);
    for(bool &faulted:manualFaults)faulted=false;
    reconcileInputs(false);
    setResult("reset",true,"Khoi tao phien moi");
  } else if(action=="arrive"){
    if(!entry["car"].isNull())return false;
    if(!gateInputs(6,1,0))return false;
    int available=SLOT_COUNT-occupiedCount()-reservedCount();
    uint32_t n=stateDoc["next_car"];char cid[16];snprintf(cid,sizeof(cid),"CAR-%03lu",(unsigned long)n);
    stateDoc["next_car"]=n+1;
    JsonObject car=cars[cid].to<JsonObject>();
    if(stateDoc["sensor_faults"].as<JsonArray>().size()>0||available<=0){
      car["status"]="DENIED";car["slot"]=nullptr;
      stateDoc["denied_count"]=stateDoc["denied_count"].as<int>()+1;
      JsonObject denial=stateDoc["last_denied"].to<JsonObject>();
      String reason=stateDoc["sensor_faults"].as<JsonArray>().size()>0?"SENSOR_UNCERTAIN":"PARKING_FULL";
      denial["car"]=cid;denial["reason"]=reason;denial["at"]=isoTime();
      setResult("arrive",false,reason=="PARKING_FULL"?"Tu choi: khong con suc chua":"Tu choi: cam bien loi");
      resultDoc["reason"]=reason;resultDoc["car"]=cid;
    }else{
      car["status"]="ENTRY_PENDING";car["slot"]=nullptr;
      entry["state"]="OPEN";entry["car"]=cid;entry["passed"]=false;
      setResult("arrive",true,"Xe den IN_A, mo barie vao");resultDoc["car"]=cid;
    }
  } else if(action=="cross_entry"){
    if(entry["car"].isNull()||entry["passed"].as<bool>()||!gateInputs(6,0,1))return false;
    entry["passed"]=true;setResult("cross_entry",true,"Xe da qua IN_B");resultDoc["car"]=entry["car"];
  } else if(action=="clear_entry"){
    if(entry["car"].isNull()||!entry["passed"].as<bool>()||!gateInputs(6,0,0))return false;
    String cid=entry["car"].as<String>();cars[cid]["status"]="ADMITTED";cars[cid]["slot"]=nullptr;
    pending.add(cid);entry["state"]="CLOSED";entry["car"]=nullptr;entry["passed"]=false;
    stateDoc["entered"]=stateDoc["entered"].as<int>()+1;
    setResult("clear_entry",true,"Xe qua cong vao, dong barie");resultDoc["car"]=cid;
  } else if(action=="park"){
    if(!findSlot(slot)||!slots[slot].isNull()||fault("IR_"+slot)||pending.size()==0)return false;
    if(stableInputs[slot=="P1"?0:slot=="P2"?1:slot=="P3"?2:slot=="P4"?3:slot=="P5"?4:5]!=1)return false;
    String cid=pending[0].as<String>();pending.remove(0);slots[slot]=cid;
    cars[cid]["status"]="PARKED";cars[cid]["slot"]=slot;
    setResult("park",true,"Xe do tai "+slot);resultDoc["car"]=cid;resultDoc["slot"]=slot;
  } else if(action=="leave"){
    if(!findSlot(slot)||!slots[slot].isNull()||!exitGate["car"].isNull())return false;
    if(!gateInputs(8,1,0)||fault("IR_"+slot))return false;
    JsonArray departed=stateDoc["departed"].as<JsonArray>();
    int index=static_cast<int>(departed.size())-1;
    while(index>=0&&departed[index]["slot"].as<String>()!=slot)--index;
    if(index<0)return false;
    String cid=departed[index]["car"].as<String>();
    if(cars[cid]["status"].as<String>()!="WAIT_EXIT")return false;
    departed.remove(static_cast<size_t>(index));
    cars[cid]["status"]="EXITING";cars[cid]["slot"]=nullptr;
    exitGate["state"]="OPEN";exitGate["car"]=cid;exitGate["passed"]=false;
    setResult("leave",true,"Xe roi "+slot+" va mo barie ra");resultDoc["car"]=cid;resultDoc["slot"]=slot;
  } else if(action=="cross_exit"){
    if(exitGate["car"].isNull()||exitGate["passed"].as<bool>()||!gateInputs(8,0,1))return false;
    exitGate["passed"]=true;setResult("cross_exit",true,"Xe da qua OUT_B");resultDoc["car"]=exitGate["car"];
  } else if(action=="clear_exit"){
    if(exitGate["car"].isNull()||!exitGate["passed"].as<bool>()||!gateInputs(8,0,0))return false;
    String cid=exitGate["car"].as<String>();cars[cid]["status"]="EXITED";
    exitGate["state"]="CLOSED";exitGate["car"]=nullptr;exitGate["passed"]=false;
    stateDoc["exited"]=stateDoc["exited"].as<int>()+1;
    setResult("clear_exit",true,"Xe da roi bai, dong barie ra");resultDoc["car"]=cid;
  } else if(action=="sensor_fault"||action=="sensor_restore"){
    const int i=sensorIndex(sensor);
    const bool inject=action=="sensor_fault";
    if(i<0 || manualFaults[i]==inject)return false;
    manualFaults[i]=inject;
    reconcileInputs(false);
    setResult(action.c_str(),true,inject?"Cam bien "+sensor+" bi khoa":
              fault(sensor)?"Da bo khoa thu cong; chua co tin hieu hop le":"Khoi phuc cam bien "+sensor);
    resultDoc["sensor"]=sensor;
  } else return false;

  incrementSeq();
  return true;
}

void processMqttCommand(const char *payload,unsigned int length) {
  JsonDocument frame;
  if(deserializeJson(frame,payload,length))return;
  if(!frame.is<JsonObject>())return;
  String commandId=frame["command_id"].isNull()?"":frame["command_id"].as<String>();
  if(!validUuid(commandId)||frame["session"].as<String>()!=sessionId||frame["expires"].as<double>()<=time(nullptr)) {
    publishAck(commandId,"rejected","STALE_COMMAND");
    return;
  }
  String fp=fingerprint(frame);String oldRun;int oldSeq=-1;
  int duplicate=duplicateReceipt(frame,fp,oldRun,oldSeq);
  if(duplicate>0){publishAck(commandId,"duplicate","",false,oldSeq,oldRun);return;}
  if(duplicate<0){publishAck(commandId,"rejected","COMMAND_ID_CONFLICT");return;}
  if(frame["run_id"].as<String>()!=stateDoc["run_id"].as<String>()||
     frame["seq"].as<long>()!=stateDoc["seq"].as<long>()) {
    publishAck(commandId,"rejected","STALE_COMMAND");return;
  }
  if(!applyCommand(frame)){
    publishAck(commandId,"rejected","STATE_INVARIANT_REJECTED");
    return;
  }
  rememberReceipt(commandId,fp);
  resultDoc["command_id"]=commandId;
  publishReport();
  publishAck(commandId,"executed");
}

void onMqttMessage(MQTTClient *,char *topic,char *payload,int length) {
  if(String(topic)!=commandTopic || length<=0 || length>2048 || commandQueued)return;
  memcpy(queuedCommand,payload,(size_t)length);
  queuedCommand[length]='\0';queuedCommandLength=(size_t)length;commandQueued=true;
}

void applySlotObservation(int i,bool active,bool reportChanges) {
  if(fault(SLOT_SENSORS[i]))return;
  JsonObject slots=stateDoc["slots"].as<JsonObject>();
  JsonObject cars=stateDoc["cars"].as<JsonObject>();
  String slot=SLOT_NAMES[i];
  if(active){
    if(!slots[slot].isNull())return;
    JsonArray pending=stateDoc["pending"].as<JsonArray>();
    if(!pending.size()&&occupiedCount()+reservedCount()>=SLOT_COUNT)return;
    String cid;
    if(pending.size()){cid=pending[0].as<String>();pending.remove(0);}
    else {
      uint32_t n=stateDoc["next_car"];char id[16];snprintf(id,sizeof(id),"CAR-%03lu",(unsigned long)n);
      cid=id;stateDoc["next_car"]=n+1;
    }
    slots[slot]=cid;JsonObject car=cars[cid].to<JsonObject>();
    car["status"]="PARKED";car["slot"]=slot;
    if(reportChanges){
      setResult("sensor_presence",true,slot+" phat hien xe");resultDoc["car"]=cid;
    }
  }else{
    if(slots[slot].isNull())return;
    String cid=slots[slot].as<String>();slots[slot]=nullptr;
    cars[cid]["status"]="WAIT_EXIT";cars[cid]["slot"]=nullptr;
    JsonObject departure=stateDoc["departed"].as<JsonArray>().add<JsonObject>();
    departure["slot"]=slot;departure["car"]=cid;
    if(reportChanges){
      setResult("sensor_presence",true,slot+" khong con xe");resultDoc["car"]=cid;
    }
  }
  if(!reportChanges)return;
  resultDoc["sensor"]=SLOT_SENSORS[i];resultDoc["active"]=active;resultDoc["slot"]=slot;
  incrementSeq();
  publishReport();
}

void applyGateObservation(int i,bool active,bool reportChanges) {
  String sensor=SENSOR_NAMES[i];
  if(fault(sensor))return;
  JsonObject gate=i<8?stateDoc["entry"].as<JsonObject>():stateDoc["exit"].as<JsonObject>();
  bool beamA=i==6||i==8;
  const char *beam=beamA?"A":"B";
  const char *other=beamA?"B":"A";
  if(gate[beam].as<bool>()==active)return;
  if(active&&gate[other].as<bool>())return;
  gate[beam]=active;
  if(!reportChanges)return;
  setResult("gate_sensor",true,sensor+"="+String(active?"1":"0"));
  resultDoc["sensor"]=sensor;resultDoc["active"]=active;
  incrementSeq();
  publishReport();
}

void reconcileInputs(bool reportChanges) {
  for(int i=0;i<SENSOR_COUNT;i++){
    const bool faulted=manualFaults[i] || stableInputs[i]==PresenceFilter::Unknown;
    if(fault(SENSOR_NAMES[i])==faulted)continue;
    setFault(i,faulted);
    if(reportChanges){
      setResult(i<SLOT_COUNT?"sensor_presence":"gate_sensor",true,
                String(SENSOR_NAMES[i])+(faulted?" mat echo":" co echo hop le"));
      resultDoc["sensor"]=SENSOR_NAMES[i];
      resultDoc["active"]=nullptr;
      incrementSeq();
      publishReport();
    }
  }
  for(int i=0;i<SLOT_COUNT;i++)if(stableInputs[i]>=0)applySlotObservation(i,stableInputs[i]==1,reportChanges);
  for(int i=SLOT_COUNT;i<SENSOR_COUNT;i++)if(stableInputs[i]==0)applyGateObservation(i,false,reportChanges);
  for(int i=SLOT_COUNT;i<SENSOR_COUNT;i++)if(stableInputs[i]==1)applyGateObservation(i,true,reportChanges);
}

void updateInputs() {
  const int i=ultrasonic.tick();
  if(i<0)return;
  const int level=ultrasonic.level(i);
  const uint16_t cm=ultrasonic.distance(i);
  if(!hasLoggedDistance[i] || level!=stableInputs[i] || abs(int(cm)-int(loggedDistance[i]))>=5){
    Serial.printf("US %s cm=%u level=%d\n",SENSOR_NAMES[i],unsigned(cm),level);
    loggedDistance[i]=cm;
    hasLoggedDistance[i]=true;
  }
  stableInputs[i]=level;
  if(!inputBaselineReady){
    if(!ultrasonic.initialized())return;
    reconcileInputs(false);
    inputBaselineReady=true;
    publishReport();
    return;
  }
  reconcileInputs(true);
}

void publishHeartbeat() {
  JsonDocument beat;beat["session"]=sessionId;beat["at"]=isoTime();
  char b[512];serializeJson(beat,b,sizeof(b));publishQos1(beatTopic,b,false);
}

void onMqttConnect() {
  if(!mqtt.subscribe(commandTopic,1)) {
    Serial.printf("MQTT SUBACK failed error=%d\n",(int)mqtt.lastError());
    mqtt.disconnect();return;
  }
  Serial.println("MQTT SUBACK QoS 1 received");
  JsonDocument status;status["online"]=true;status["session"]=sessionId;
  char b[512];serializeJson(status,b,sizeof(b));publishQos1(statusTopic,b,true);
  publishHeartbeat();publishReport();
  Serial.println("MQTT connected");
  Serial.println("V2 command subscribed");
  Serial.println("MQTT connected; V2 command subscribed");
}

void setup() {
  Serial.begin(115200);
  display.begin();
  ultrasonic.begin();
  entryServo.setPeriodHertz(50);exitServo.setPeriodHertz(50);
  entryServo.attach(ENTRY_SERVO_PIN);exitServo.attach(EXIT_SERVO_PIN);
  entryServo.write(SERVO_CLOSED);exitServo.write(SERVO_CLOSED);
  initializeState(0);
  bootId=makeUuid();

  char profile[24];
#ifdef PARKING_DEFAULT_PUBLIC_TEST
  strlcpy(profile,"public-test",sizeof(profile));
  publicTestProfile=true;
  Serial.println("Public test broker selected; use demo data only. Anyone may observe or publish on public topics.");
#else
  Serial.println("MQTT profile [cloud/public-test]:");
  if(!readLine(profile,sizeof(profile))){Serial.println("Invalid profile");for(;;)delay(1000);}
  publicTestProfile=strcmp(profile,"public-test")==0;
  if(!publicTestProfile&&strcmp(profile,"cloud")!=0){Serial.println("Unknown profile");for(;;)delay(1000);}
#endif
  if(publicTestProfile){
    strlcpy(host,"test.mosquitto.org",sizeof(host));
    topicRoot="smartparking/public-test/spiot3d-7e39c1/v2";
    mqttUser[0]='\0';
#ifndef PARKING_DEFAULT_PUBLIC_TEST
    Serial.println("Public test broker selected; use demo data only. Anyone may observe or publish on public topics.");
#endif
  }else{
    Serial.println("Enter MQTT password as one line (username is smartparking; password is not stored):");
    if(!readLine(mqttPassword,sizeof(mqttPassword))){Serial.println("MQTT password input missing or too long; contents were not displayed.");for(;;)delay(1000);}
    Serial.println("MQTT password received; contents hidden.");
  }
  mqttUser[sizeof(mqttUser)-1]='\0';
  Serial.println("Connecting WiFi Wokwi-GUEST...");
  WiFi.begin("Wokwi-GUEST","",6);
  while(WiFi.status()!=WL_CONNECTED){updateLocalHardware();delay(1);}
  Serial.println("WIFI connected");
  configTime(0,0,"pool.ntp.org","time.google.com");
  tls.setCACert(publicTestProfile?mosquittoTestCA:deploymentCA);
  mqtt.begin(host,8883,mqttTransport);mqtt.onMessageAdvanced(onMqttMessage);
  mqtt.setTimeout(2000);mqtt.setKeepAlive(8);
  snprintf(commandTopic,sizeof(commandTopic),"%s/%s/command",topicRoot,DEVICE_ID);
  snprintf(ackTopic,sizeof(ackTopic),"%s/%s/ack",topicRoot,DEVICE_ID);
  snprintf(reportTopic,sizeof(reportTopic),"%s/%s/telemetry",topicRoot,DEVICE_ID);
  snprintf(beatTopic,sizeof(beatTopic),"%s/%s/heartbeat",topicRoot,DEVICE_ID);
  snprintf(statusTopic,sizeof(statusTopic),"%s/%s/status",topicRoot,DEVICE_ID);
}

void updateLocalHardware() {
  updateInputs();
  const bool entryOpen=stateDoc["entry"]["state"].as<String>()=="OPEN";
  const bool exitOpen=stateDoc["exit"]["state"].as<String>()=="OPEN";
  if(entryOpen!=entryServoOpen){
    entryServo.write(entryOpen?SERVO_OPEN:SERVO_CLOSED);
    entryServoOpen=entryOpen;
  }
  if(exitOpen!=exitServoOpen){
    exitServo.write(exitOpen?SERVO_OPEN:SERVO_CLOSED);
    exitServoOpen=exitOpen;
  }
  display.ensureReady(millis());
  display.update(stateDoc,stableInputs,inputBaselineReady,false,mqtt.connected(),mqtt.connected(),millis());
}

void loop() {
  updateLocalHardware();
  if(WiFi.status()!=WL_CONNECTED){delay(50);return;}
  if(!mqtt.connected()){
    if(millis()-dialAt<3000)return;
    dialAt=millis();sessionId=makeUuid();
    char clientId[40];snprintf(clientId,sizeof(clientId),"parking-wokwi-%s",bootId.substring(0,8).c_str());
    char willPayload[192];
    snprintf(willPayload,sizeof(willPayload),"{\"online\":false,\"session\":\"%s\"}",sessionId.c_str());
    mqtt.setWill(statusTopic,willPayload,true,1);
    bool connected=publicTestProfile?mqtt.connect(clientId):mqtt.connect(clientId,mqttUser,mqttPassword);
    if(!connected){
      Serial.printf("MQTT connect failed error=%d\n",(int)mqtt.lastError());return;
    }
    onMqttConnect();
  }
  mqtt.loop();
  if(commandQueued) {
    const size_t length=queuedCommandLength;
    commandQueued=false;queuedCommandLength=0;
    processMqttCommand(queuedCommand,(unsigned int)length);
  }
  if(millis()>=nextHeartbeatAt){nextHeartbeatAt=millis()+2000;publishHeartbeat();}
  if(millis()>=nextReportAt){nextReportAt=millis()+1500;publishReport();}
}
