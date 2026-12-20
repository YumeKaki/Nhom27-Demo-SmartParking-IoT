import test from 'node:test';
import assert from 'node:assert/strict';
import {mergeIncomingDashboardState,wokwiSyncDiagnostics} from '../web/serial-contract.js';

const names=['IR_P1','IR_P2','IR_P3','IR_P4','IR_P5','IR_P6','IN_A','IN_B','OUT_A','OUT_B'];
const raw=()=>Object.fromEntries(names.map(n=>[n,0]));
const state=(revision=1,seq=6,patch={})=>({
  physical:{run_id:'run-A',seq,generated_at:'2026-12-12T02:30:00Z',sensors:raw()},
  reported:{run_id:'run-A',seq,generated_at:'2026-12-12T02:30:00Z',sensors:raw()},
  transport:{kind:'WOKWI_SERIAL',stream_id:'backend-1',stream_started_at:1000,revision,stale:false,
    network_online:true,boot_id:'boot-A',...patch},
});

function withPins(input) {
  return {...input,transport:{...input.transport,gpio:{
    raw:raw(),debounced:raw(),run_id:'run-A',boot_id:'boot-A',seq:input.physical.seq,
    sample_age:1,fresh:true,baseline_ready:true,oled:{ready:true,i2c_found:true},
  }}};
}

test('PONG heartbeat updates transport health when device seq is unchanged',()=>{
  const prev=state(7,6);
  const next=state(8,6,{stale:true,network_online:false});
  const merged=mergeIncomingDashboardState(prev,next);
  assert.equal(merged.transport.stale,true);
  assert.equal(merged.physical.seq,6);
});

test('older WebSocket/HTTP revision cannot roll back current sensor state or health',()=>{
  const prev=state(12,7);
  const stale=state(10,6,{stale:true});
  assert.equal(mergeIncomingDashboardState(prev,stale),prev);
});

test('out-of-order device snapshot keeps verified physical while updating transport',()=>{
  const prev=state(11,7),late=state(12,6,{stale:true});
  const got=mergeIncomingDashboardState(prev,late);
  assert.equal(got.physical.seq,7);
  assert.equal(got.reported.seq,7);
  assert.equal(got.transport.stale,true);
});

test('backend restart accepts its new authoritative state even with lower seq',()=>{
  const prev=state(11,7);
  const restart=state(1,2,{stream_id:'backend-2',stream_started_at:2000,stale:true});
  assert.equal(mergeIncomingDashboardState(prev,restart),restart);
});

test('GPIO evidence compares RAW, stable switch and firmware without faking slots',()=>{
  const matching=wokwiSyncDiagnostics(withPins(state()));
  assert.equal(matching.status,'GPIO / FW ĐỒNG BỘ');
  assert.equal(matching.rows.find(x=>x.name==='IR_P2').status,'KHỚP');
  const mismatch=withPins(state());
  mismatch.transport.gpio.raw.IR_P2=1;
  mismatch.transport.gpio.debounced.IR_P2=1;
  const d=wokwiSyncDiagnostics(mismatch);
  assert.equal(d.status,'LỆCH 1 SENSOR');
  assert.equal(d.rows.find(x=>x.name==='IR_P2').status,'LỆCH SW/FW');
  assert.equal(mismatch.physical.sensors.IR_P2,0);
});

test('never report matching pins from stale session, new seq, or missing evidence',()=>{
  let s=withPins(state());
  s.transport.stale=true;
  assert.equal(wokwiSyncDiagnostics(s).fresh,false);
  s=withPins(state());s.transport.gpio.seq=5;
  assert.match(wokwiSyncDiagnostics(s).status,/SEQ/);
  s=withPins(state());s.transport.gpio.boot_id='old-boot';
  assert.equal(wokwiSyncDiagnostics(s).fresh,false);
  s=state();
  assert.match(wokwiSyncDiagnostics(s).status,/CHỜ PONG/);
});

test('debouncing or reported fault are distinct from definitive mismatch',()=>{
  let s=withPins(state());s.transport.gpio.raw.IN_A=1;
  assert.equal(wokwiSyncDiagnostics(s).rows.find(x=>x.name==='IN_A').status,'ĐANG LẤY MẪU');
  s=withPins(state());s.physical.sensors.IN_A=null;
  assert.equal(wokwiSyncDiagnostics(s).rows.find(x=>x.name==='IN_A').status,'CẢM BIẾN LỖI');
});

test('MQTT/local mode has no Wokwi diagnostic panel',()=>{
  const s=state();s.transport.kind='MQTT_DEVICE';
  assert.equal(wokwiSyncDiagnostics(s),null);
});

test('late response from an older backend instance cannot replace new boot state',()=>{
  const previous=state(3,2,{stream_id:'backend-new',stream_started_at:2000});
  const oldResponse=state(8,9,{stream_id:'backend-old',stream_started_at:1000});
  assert.equal(mergeIncomingDashboardState(previous,oldResponse),previous);
});
