/** Pure read-model helpers. MQTT / local simulator behavior remains unchanged. */
export function acceptIncomingSnapshot(previous, incoming) {
  if (!incoming) return !previous;
  if (!previous) return true;
  // A new boot/reset has a new run_id and may legitimately start at seq=0.
  // The backend validates device boot/session before forwarding the snapshot.
  if (incoming.run_id !== previous.run_id) return true;
  if (incoming.seq < previous.seq) return false;
  if (incoming.seq > previous.seq) return true;
  return String(incoming.generated_at || '') >= String(previous.generated_at || '');
}

export function serialGateButtons(state) {
  const entry = state.entry, exitGate = state.exit;
  return {
    arrive: Boolean(entry.car) || !entry.A || entry.B,
    crossEntry: !entry.car || entry.A || !entry.B || Boolean(entry.passed),
    clearEntry: !entry.car || !entry.passed || entry.A || entry.B,
    crossExit: !exitGate.car || exitGate.A || !exitGate.B || Boolean(exitGate.passed),
    clearExit: !exitGate.car || !exitGate.passed || exitGate.A || exitGate.B,
  };
}

export function serialSlotControl(state, slot, ultrasonic=false) {
  if (state.slots[slot]) return {label:ultrasonic?'Chờ cảm biến ' + slot + ' trống':'Gạt ' + slot + ' OFF', action:null, disabled:true};
  const departed = Array.isArray(state.departed) &&
    state.departed.some(x=>x && x.slot===slot);
  if (!departed) return {label:ultrasonic?'Chờ xe rời ' + slot:'Gạt ' + slot + ' ON', action:null, disabled:true};
  const gate = state.exit;
  return {label:gate.A && !gate.B ? 'Cho ra cổng' : ultrasonic?'Chờ cảm biến OUT_A':'Bật OUT_A trước',
          action:'leave', disabled:Boolean(gate.car) || !gate.A || gate.B};
}

export function serialNextStep(state, stale=false, ultrasonic=false) {
  if (stale) return 'WOKWI OFFLINE/PAUSE: giữ Simulator đang Run và chờ device_online trước khi bấm lệnh.';
  const entry=state.entry, exitGate=state.exit;
  const sensor=(name,active)=>ultrasonic
    ? `${name} ${active?'gần xe (khoảng 20 cm)':'clear (khoảng 150 cm)'}`
    : `gạt ${name} ${active?'ON':'OFF'}`;
  if (entry.car) {
    if (!entry.passed && entry.A) return `${sensor('IN_A',false)}, sau đó ${sensor('IN_B',true)} trên Wokwi.`;
    if (!entry.passed && entry.B) return 'Đã phát hiện IN_B: bấm “Xe qua barie vào”.';
    if (entry.passed && entry.B) return `${sensor('IN_B',false)} trên Wokwi để clear vùng cổng.`;
    if (entry.passed && !entry.A && !entry.B) return 'Bấm “Xe qua hết cổng” để đóng servo IN.';
    return ultrasonic?'Kiểm tra khoảng cách IN_A/IN_B; hai vùng cảm biến không được cùng phát hiện xe.':'Kiểm tra lại hai switch IN_A/IN_B (không bật đồng thời).';
  }
  if (exitGate.car) {
    if (!exitGate.passed && exitGate.A) return `${sensor('OUT_A',false)}, sau đó ${sensor('OUT_B',true)} trên Wokwi.`;
    if (!exitGate.passed && exitGate.B) return 'Đã phát hiện OUT_B: bấm “Xe qua barie ra”.';
    if (exitGate.passed && exitGate.B) return `${sensor('OUT_B',false)} trên Wokwi để clear vùng cổng.`;
    if (exitGate.passed && !exitGate.A && !exitGate.B) return 'Bấm “Xe rời khỏi cổng” để đóng servo OUT.';
    return ultrasonic?'Kiểm tra khoảng cách OUT_A/OUT_B; hai vùng cảm biến không được cùng phát hiện xe.':'Kiểm tra lại hai switch OUT_A/OUT_B (không bật đồng thời).';
  }
  if (exitGate.A && Array.isArray(state.departed) && state.departed.length)
    return ultrasonic?'Xe đã rời chỗ; cho HC-SR04 OUT_A phát hiện xe, rồi bấm “Cho ra cổng”.':'Xe đã rời chỗ và OUT_A ON: tại ô tương ứng bấm “Cho ra cổng”.';
  if (state.pending?.length) return ultrasonic?'Xe đã vào: giảm khoảng cách HC-SR04 P1–P6 xuống khoảng 20 cm để xác nhận đỗ.':'Xe đã vào: gạt switch P1–P6 ON để phát hiện đỗ thật.';
  if (!entry.A && entry.B) return ultrasonic?'IN_B còn phát hiện xe: tăng khoảng cách lên khoảng 150 cm, sau đó cho IN_A phát hiện xe.':'IN_B đang ON: gạt IN_B OFF, sau đó bật IN_A.';
  if (entry.A) return ultrasonic?'IN_A phát hiện xe: bấm “Xe đến cổng vào” để gửi command mở servo IN.':'IN_A đã phát hiện: bấm “Xe đến cổng vào” để mở servo IN.';
  if (Array.isArray(state.departed) && state.departed.length)
    return ultrasonic?'Xe đã rời ô: cho OUT_A phát hiện xe rồi bấm “Cho ra cổng” ở vị trí tương ứng.':'Xe đã gạt ô OFF: bật OUT_A, sau đó bấm “Cho ra cổng” ở ô tương ứng.';
  return ultrasonic?'Bắt đầu: cho HC-SR04 IN_A phát hiện xe (khoảng 20 cm), hoặc giảm khoảng cách P2 để thử cảm biến ô.':'Bắt đầu: bật IN_A để mô phỏng xe đến; hoặc gạt P2 ON để thử cảm biến ô đỗ.';
}


/** Do not let a late HTTP poll or older WS packet roll back a verified state.
 * Transport status is independent of device state revisions and may advance
 * while the ESP32 seq stays constant (PONG, pause, stale, reconnect).
 */
export function mergeIncomingDashboardState(previous, incoming) {
  if (!incoming || !incoming.transport) return previous || null;
  if (!previous) return incoming;
  const before = previous.transport || {}, after = incoming.transport;
  const sameStream = before.stream_id && before.stream_id === after.stream_id;
  if (sameStream && Number.isInteger(before.revision) && Number.isInteger(after.revision) &&
      after.revision < before.revision) return previous;
  // When the server restarts, its fresh stream is authoritative even if its
  // persisted snapshot is older than the previous browser-side cache.
  if (before.stream_id && after.stream_id && before.stream_id !== after.stream_id) {
    // A delayed response from the *previous* backend instance must not
    // supersede a newer backend after a restart.
    if (Number.isFinite(before.stream_started_at) && Number.isFinite(after.stream_started_at) &&
        after.stream_started_at < before.stream_started_at) return previous;
    return incoming;
  }
  if (!incoming.physical) return incoming;
  if (!acceptIncomingSnapshot(previous.physical, incoming.physical)) {
    return {...incoming, physical:previous.physical, reported:previous.reported};
  }
  return incoming;
}

/** Match GPIO evidence to the current accepted run, not a previous Wokwi boot.
 * Difference != a failed transport: the FSM may reject an observation safely.
 */
export function wokwiSyncDiagnostics(state) {
  if (state?.transport?.kind !== 'WOKWI_SERIAL') return null;
  const t=state.transport, snap=state.physical, sample=t.gpio;
  const names=['IR_P1','IR_P2','IR_P3','IR_P4','IR_P5','IR_P6','IN_A','IN_B','OUT_A','OUT_B'];
  const fresh=Boolean(!t.stale && t.network_online && sample?.fresh &&
    sample?.run_id === snap?.run_id && sample?.boot_id === t.boot_id &&
    Number.isInteger(sample?.seq) && sample?.seq === snap?.seq && sample?.baseline_ready);
  const rows=names.map(name=>{
    const raw=sample?.raw?.[name];
    const sw=sample?.debounced?.[name];
    const fw=snap?.sensors?.[name];
    let status='CHỜ DỮ LIỆU';
    if (fresh && (fw===null || ![0,1,true,false].includes(fw))) status='CẢM BIẾN LỖI';
    else if (fresh && raw !== sw) status='ĐANG LẤY MẪU';
    else if (fresh && Number(sw) !== Number(fw)) status='LỆCH SW/FW';
    else if (fresh) status='KHỚP';
    const fmt=v=>v===1||v===true?'1':v===0||v===false?'0':'—';
    return {name, raw:fmt(raw), sw:fmt(sw), fw:fmt(fw), status};
  });
  const mismatches=rows.filter(r=>r.status==='LỆCH SW/FW');
  const sampling=rows.filter(r=>r.status==='ĐANG LẤY MẪU');
  const faults=rows.filter(r=>r.status==='CẢM BIẾN LỖI');
  let status='CHỜ PONG GPIO / PHIÊN MỚI';
  if (t.stale || !t.network_online) status='OFFLINE / TELEMETRY CŨ';
  else if (sample && !sample.baseline_ready) status='ESP32 ĐANG KHỞI TẠO INPUT';
  else if (sample && sample.seq !== snap?.seq) status='CHỜ GPIO CHO SEQ MỚI';
  else if (fresh && sample.storage_fault) status='LỖI LƯU NVS';
  else if (fresh && mismatches.length) status=`LỆCH ${mismatches.length} SENSOR`;
  else if (fresh && sampling.length) status='ĐANG DEBOUNCE';
  else if (fresh && faults.length) status=`LỖI ${faults.length} SENSOR`;
  else if (fresh) status='GPIO / FW ĐỒNG BỘ';
  return {status, fresh, mismatches, rows, seq:snap?.seq,
          run_id:snap?.run_id, boot_id:t.boot_id,
          sample_age:sample?.sample_age, oled:sample?.oled, storage_fault:sample?.storage_fault};
}
