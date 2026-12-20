import {ict} from './inspector.js';
import {mergeIncomingDashboardState,wokwiSyncDiagnostics} from './serial-contract.js';

const $ = id => document.getElementById(id);
let displayedState=null, socket=null;
function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
const sensorDetected = value => value === true || value === 1;

function renderWokwiSync(state) {
  const diag=wokwiSyncDiagnostics(state);
  $('wokwiSyncPanel').hidden=!diag;
  if(!diag)return;
  $('wokwiSyncStatus').textContent=diag.status;
  $('wokwiSyncMeta').textContent=`Run ${String(diag.run_id||'—').slice(0,8)} · Seq ${diag.seq??'—'} · Boot ${String(diag.boot_id||'—').slice(0,8)} · GPIO ${diag.sample_age??'—'} s`;
  const oled=diag.oled;
  $('wokwiOledStatus').textContent=!oled?'OLED: chưa có chẩn đoán':
    `OLED: ${oled.ready?'READY':oled.i2c_found?'INIT FAILED':'I2C NOT FOUND'}`;
  $('wokwiSyncRows').replaceChildren(...diag.rows.map(r=>{
    const tile=node('div','');
    tile.className='sync-cell'+(r.status==='LỆCH SW/FW'?' sync-error':r.status==='KHỚP'?' sync-ok':'');
    tile.append(node('strong',r.name),node('span',`RAW ${r.raw} · SW ${r.sw} · FW ${r.fw}`),node('small',r.status));
    return tile;
  }));
}

function render(incoming) {
  const state=mergeIncomingDashboardState(displayedState,incoming);
  if(!state || state===displayedState)return;
  displayedState=state;
  const s=state.reported||state.physical, t=state.transport;
  const transportLabel=t.kind==='WOKWI_SERIAL'?'WOKWI RFC2217':
    'MQTT '+(t.external_mqtt_connected?'đã kết nối':'chưa kết nối');
  $('health').textContent=[t.kind,transportLabel,
    'Tuổi telemetry '+(t.telemetry_age??'—')+' s',
    'Thiết bị '+(t.device_online===undefined?'mô phỏng local':t.device_online?'online':'offline'),
    t.stale?'DỮ LIỆU CŨ / CHỜ KẾT NỐI':'Đã nhận telemetry'].join(' · ');
  $('health').className=t.stale?'warn':'';
  renderWokwiSync(state);
  if(t.kind==='WOKWI_SERIAL' && s?.demo){
    $('wokwiSyncPanel').hidden=true;
    $('health').textContent+=' · ESP32 virtual: '+s.demo.status+' '+(s.demo.command||'');
  }
  if(!s){
    $('metrics').replaceChildren();$('slots').replaceChildren();$('sensors').replaceChildren();
    $('alerts').textContent='Chưa có telemetry';$('gates').textContent='—';
    $('version').textContent='Chờ phiên thiết bị';return;
  }
  const c=s.counts;
  const metrics=[['Sức chứa',c.capacity],['Đã đỗ',c.occupied],['Đã giữ chỗ',c.reserved],
    ['Trống vật lý',c.physically_free],['Có thể tiếp nhận',c.admittable],
    ['Sử dụng',Math.round(100*c.occupied/c.capacity)+'%']];
  $('metrics').replaceChildren(...metrics.map(([label,v])=>{
    const tile=node('div',label);tile.append(node('strong',v));return tile;
  }));
  $('slots').replaceChildren(...Object.entries(s.slots).map(([id,car])=>{
    const fault=s.sensor_faults.includes('IR_'+id);
    const tile=node('div',id+' · '+(car?'Có xe · '+car:'Trống')+(fault?' · lỗi IR':''));
    tile.className='slot'+(car?' busy':'')+(fault?' fault':'');return tile;
  }));
  $('gates').textContent='Cổng vào '+s.entry.state+' · Cổng ra '+s.exit.state;
  $('sensors').replaceChildren(...Object.entries(s.sensors).map(([id,value])=>{
    const active=sensorDetected(value);
    const status=value===null?'LỖI / ?':active?'PHÁT HIỆN':'KHÔNG CÓ XE';
    const tile=node('div',id+' · '+status);
    tile.className='sensor'+(value===null?' fault':active?' active':'');
    return tile;
  }));
  $('alerts').textContent=[t.stale&&'Dữ liệu không còn live',c.available===0&&'Đã hết sức chứa',
    ...s.sensor_faults.map(id=>'Lỗi '+id)].filter(Boolean).join(' · ')||'Bình thường';
  $('version').textContent='run_id '+s.run_id+' · seq '+s.seq;
}
async function read(url){
  const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(4000)});
  if(!r.ok)throw Error('HTTP '+r.status);
  return r.json();
}
async function refresh(){
  try{render(await read('/api/state'));}
  catch{
    $('health').textContent='Không kết nối được backend · trạng thái hiển thị là bản lưu cuối';
    $('health').className='warn';
    if(!$('wokwiSyncPanel').hidden) $('wokwiSyncStatus').textContent='BACKEND OFFLINE';
  }
  // History is optional and must not replace a successful live sensor update
  // with a misleading "backend disconnected" warning.
  try{
    const [events,telemetry]=await Promise.all([read('/api/events?limit=8'),read('/api/telemetry?limit=8')]);
    $('events').replaceChildren(...events.map(e=>node('li',ict(e.at)+' · #'+e.seq+' · '+e.description)));
    $('history').replaceChildren(...telemetry.filter(e=>e.payload?.counts).map(e=>
      node('li',ict(e.at)+' · #'+e.seq+' · '+e.payload.counts.occupied+'/'+e.payload.counts.capacity)));
  }catch(err){console.warn('Dashboard history temporarily unavailable',err);}
  finally{setTimeout(refresh,1500);}
}
function connect(){
  const url=(location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws';
  const ws=socket=new WebSocket(url);
  ws.onmessage=event=>{
    if(socket!==ws)return;
    try{const frame=JSON.parse(event.data);if(frame.data)render(frame.data);}
    catch(err){console.warn('Invalid realtime update',err);}
  };
  ws.onclose=()=>{if(socket===ws){socket=null;setTimeout(connect,3000);}};
  ws.onerror=()=>ws.close();
}
refresh();
connect();
