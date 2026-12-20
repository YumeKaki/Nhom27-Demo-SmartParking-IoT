import assert from 'node:assert/strict';
import test from 'node:test';
import {ict, rows} from '../web/inspector.js';

test('compact keeps business transitions, raw keeps each telemetry packet', () => {
  const report = (at, changes={}) => ({topic:'iot/telemetry',payload:{snapshot:{
    run_id:'r', seq:0, generated_at:at, sensors:{A:1}, entry:{state:'OPEN'},
    sensor_faults:[], data_quality:'GOOD', ...changes
  }}});
  const messages = [report(8), {topic:'iot/heartbeat',payload:{}}, report(7),
    report(6,{sensors:{A:null}}), report(5,{entry:{state:'CLOSED'}}),
    report(4,{sensor_faults:['A']}), report(3,{data_quality:'STALE'}),
    report(2), report(1,{run_id:'another'}), report(0,{seq:1})];
  const compact = rows(messages,'ALL',false);
  assert.deepEqual(compact.map(r=>r.count),[2,1,1,1,1,1,1,1]);
  assert.deepEqual(rows(messages,'TELEMETRY',true).map(r=>r.m),
    messages.filter(m=>m.topic==='iot/telemetry'));
  assert.equal(rows(messages,'STATUS',true).length,1);
  assert.equal(ict('2026-11-28T19:01:02Z'),'02:01:02 ICT');
});
