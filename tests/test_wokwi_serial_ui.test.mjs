import assert from 'node:assert/strict';
import test from 'node:test';
import {acceptIncomingSnapshot,serialGateButtons,serialSlotControl,serialNextStep} from '../web/serial-contract.js';

test('dashboard accepts new device run even when seq drops, rejects stale same run',()=>{
  const prev={run_id:'old',seq:21,generated_at:'2026-12-12T01:01:01Z'};
  assert.equal(acceptIncomingSnapshot(prev,{...prev,seq:20}),false);
  assert.equal(acceptIncomingSnapshot(prev,{...prev,seq:21,generated_at:'2026-12-12T01:00:00Z'}),false);
  assert.equal(acceptIncomingSnapshot(prev,{run_id:'new',seq:0,generated_at:'2026-12-12T01:02:00Z'}),true);
});

test('serial entry controls are driven by physical beams and confirmed passage',()=>{
  const state={entry:{state:'CLOSED',car:null,A:false,B:false,passed:false},exit:{state:'CLOSED',car:null,A:false,B:false,passed:false}};
  assert.equal(serialGateButtons(state).arrive,true);
  state.entry.A=true;
  assert.equal(serialGateButtons(state).arrive,false);
  state.entry.car='CAR-1';state.entry.state='OPEN';
  state.entry.A=false;state.entry.B=true;
  assert.equal(serialGateButtons(state).crossEntry,false);
  state.entry.passed=true;
  assert.equal(serialGateButtons(state).crossEntry,true);
  state.entry.B=false;
  assert.equal(serialGateButtons(state).clearEntry,false);
});

test('slot actions never fake sensor state in Wokwi mode',()=>{
  const state={slots:{P2:'CAR-1'},departed:[],exit:{car:null,A:false,B:false}};
  assert.equal(serialSlotControl(state,'P2').disabled,true);
  state.slots.P2=null;
  assert.equal(serialSlotControl(state,'P2').action,null);
  state.departed=[{car:'CAR-1',slot:'P2'}];
  assert.equal(serialSlotControl(state,'P2').disabled,true);
  state.exit.A=true;
  assert.deepEqual(serialSlotControl(state,'P2'),{label:'Cho ra cổng',action:'leave',disabled:false});
});


test('operator guidance describes Wokwi switch-first sequence',()=>{
  const state={entry:{car:null,A:false,B:false,passed:false},exit:{car:null,A:false,B:false,passed:false},pending:[],departed:[]};
  assert.match(serialNextStep(state), /IN_A/);
  state.entry.A=true;
  assert.match(serialNextStep(state), /Xe đến cổng vào/);
  state.entry.car='CAR-1';
  assert.match(serialNextStep(state), /IN_A OFF/);
  state.entry.A=false;state.entry.B=true;
  assert.match(serialNextStep(state), /Xe qua barie vào/);
  state.entry.passed=true;state.entry.B=false;
  assert.match(serialNextStep(state), /Xe qua hết cổng/);
  assert.match(serialNextStep(state,true), /PAUSE/);
});

test('HC-SR04 guidance uses distance bands and does not tell operators to toggle switches',()=>{
  const state={entry:{car:null,A:false,B:false,passed:false},exit:{car:null,A:false,B:false,passed:false},pending:[],departed:[]};
  assert.match(serialNextStep(state,false,true),/HC-SR04 IN_A.*20 cm/);
  state.entry.A=true;state.entry.car='CAR-1';
  assert.match(serialNextStep(state,false,true),/IN_A clear.*150 cm.*IN_B gần xe.*20 cm/);
  state.entry.A=false;state.entry.B=true;
  assert.match(serialNextStep(state,false,true),/Xe qua barie vào/);
  state.entry.passed=true;state.entry.B=true;
  assert.match(serialNextStep(state,false,true),/IN_B clear.*150 cm/);
  state.entry.B=false;
  assert.match(serialNextStep(state,false,true),/Xe qua hết cổng/);
  assert.equal(serialSlotControl({slots:{P2:'CAR-1'},departed:[],exit:{car:null,A:false,B:false}},'P2',true).label,
    'Chờ cảm biến P2 trống');
});
