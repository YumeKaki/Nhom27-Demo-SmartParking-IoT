import { ParkingScene } from './scene3d.js';
import { drawLog, ict } from './inspector.js';
import { mergeIncomingDashboardState, wokwiSyncDiagnostics, serialGateButtons, serialSlotControl, serialNextStep } from './serial-contract.js';

const $ = id => document.getElementById(id);
let current=null, busy=false, token='', toastTimer=0, socket=null;
let inspectorMessages=[];
function refreshInspector(){
  drawLog($('messageLog'), inspectorMessages, $('logFilter').value, $('rawView').getAttribute('aria-pressed')==='true');
}
const scene=new ParkingScene($('scene'), slot => {
  if(!current)return;
  if(current.physical?.demo && current.transport?.kind==='WOKWI_SERIAL') { $('demoText').focus(); return; }
  if(current.transport?.kind==='WOKWI_SERIAL' || current.physical?.mode==='WOKWI_MQTT_DEVICE') {
    toast('Điều chỉnh cảm biến ' + slot + ' trong Wokwi. Khi xe rời ô, cho OUT_A phát hiện xe rồi bấm Cho ra cổng.', false);
    return;
  }
  const occupied=!!current.physical.slots[slot];
  execute(occupied?'leave':'park',{slot});
});
const stateAction={arrive:'arrive',crossEntry:'cross_entry',clearEntry:'clear_entry',crossExit:'cross_exit',clearExit:'clear_exit'};
function renderWokwiSync(data){
  const panel=$('wokwiSyncPanel');if(!panel)return;
  const diag=wokwiSyncDiagnostics(data);
  panel.hidden=!diag;
  if(!diag)return;
  $('wokwiSyncStatus').textContent=diag.status;
  $('wokwiSyncStatus').className=diag.fresh&&!diag.mismatches.length?'tag sync-good':'tag sync-warn';
  $('wokwiSyncMeta').textContent=`RUN ${String(diag.run_id||'—').slice(0,8)} · SEQ ${diag.seq??'—'} · BOOT ${String(diag.boot_id||'—').slice(0,8)} · GPIO ${diag.sample_age??'—'} s`;
  const oled=diag.oled;
  $('wokwiOledStatus').textContent= !oled?'OLED: chưa có chẩn đoán':
    `OLED: ${oled.ready?'READY':oled.i2c_found?'INIT FAILED':'I2C NOT FOUND'}`;
  $('wokwiSyncRows').innerHTML=diag.rows.map(r=>
    `<div class="sync-cell ${r.status==='LỆCH SW/FW'?'sync-error':r.status==='KHỚP'?'sync-ok':''}">`+
    `<strong>${r.name}</strong><span>RAW ${r.raw} · SW ${r.sw} · FW ${r.fw}</span><small>${r.status}</small></div>`
  ).join('');
}

const sensorDetected=value=>value===true||value===1;
function escapeHtml(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function toast(msg,error=false){const n=$('toast');n.textContent=msg;n.classList.toggle('error',error);n.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>n.classList.remove('show'),3400)}
function showBackendDisconnected(){
  $('transportStatus').textContent='BACKEND OFFLINE';
  $('dataQuality').textContent='KHÔNG XÁC MINH';
  $('sceneHint').textContent='Dữ liệu hiển thị là bản cuối; không kết nối được backend.';
  document.querySelector('.viewport-panel').classList.add('stale');
  if(!$('wokwiSyncPanel').hidden) $('wokwiSyncStatus').textContent='BACKEND OFFLINE';
  for(const id of Object.keys(stateAction)) $(id).disabled=true;
  $('slotControls').querySelectorAll('button[data-slot]').forEach(b=>b.disabled=true);
}

function setBusy(next){busy=next;document.querySelectorAll('.action,.scenario,.slot-item button,.small-btn,.reset-btn').forEach(el=>{el.disabled=next;if(el.matches('.action,.scenario,.slot-item button,.small-btn,.reset-btn'))el.setAttribute('aria-busy',String(next))})}
async function fetchJson(url,options){let response=await fetch(url,options);let data=await response.json();if(!response.ok){if(response.status===401 && options){token=window.prompt('Demo có token. Nhập PARKING_DEMO_TOKEN:')||'';response=await fetch(url,{...options,headers:{...options.headers,'X-Demo-Token':token}});data=await response.json()}if(!response.ok)throw Error(data.detail||`HTTP ${response.status}`)}return data}
async function execute(action,extra={}){
  if(busy)return null;
  setBusy(true);
  toast('Đang chờ backend, ESP32 ACK và state xác nhận…');
  try{const data=await fetchJson('/api/command',{method:'POST',headers:{'Content-Type':'application/json',...(token?{'X-Demo-Token':token}:{})},body:JSON.stringify({action,...extra})});render(data.state);toast(data.result.description,data.result.accepted===false);updateEvents();updateHistory();return data.result}catch(err){toast(err.message,true);return null}
  finally{setBusy(false);if(current)render(current)}
}
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function step(action,extra={},allowDenied=false){
  const data=await fetchJson('/api/command',{method:'POST',headers:{'Content-Type':'application/json',...(token?{'X-Demo-Token':token}:{})},body:JSON.stringify({action,...extra})});render(data.state);
  if(data.result.accepted===false&&!allowDenied)throw Error(data.result.description);
  return data.result;
}
async function entrySequence(){
  if(!current||current.physical.counts.admittable===0)throw Error('Không còn sức chứa hoặc đang có lỗi cảm biến');
  await step('arrive');await sleep(780);await step('cross_entry');await sleep(660);await step('clear_entry');await sleep(510);
  const slot=Object.keys(current.physical.slots).find(s=>!current.physical.slots[s]&&!current.physical.sensor_faults.includes('IR_'+s));
  if(!slot)throw Error('Không còn ô có thể đỗ');await step('park',{slot});await sleep(420);
}
async function exitSequence(){
  if(!current)throw Error('Không có trạng thái bãi');
  const slot=Object.keys(current.physical.slots).find(s=>!!current.physical.slots[s]);
  if(!slot)throw Error('Chưa có xe trong ô để đưa ra');
  await step('leave',{slot});await sleep(700);await step('cross_exit');await sleep(690);await step('clear_exit');
}
async function scenario(name){
  if(busy)return;
  setBusy(true);
  try{
    if(name==='entry')await entrySequence();
    else if(name==='exit')await exitSequence();
    else if(name==='full'){
      if(current.physical.entry.car||current.physical.pending.length)throw Error('Hoàn tất các lượt đang giữ chỗ trước khi thử bãi đầy');
      for(let i=0;i<current.physical.counts.capacity;i++){if(!current.physical.counts.available)break;await entrySequence();await sleep(220)}
      const denial=await step('arrive',{},true); // Valid denial is a PASS condition, not scenario failure
      if(denial.accepted!==false||denial.reason!=='PARKING_FULL')throw Error('Chưa kiểm chứng được từ chối khi bãi đầy');
    }else if(name==='recovery'){
      if(current.physical.network_online){await step('network_off');await sleep(1900);await step('network_on')}
      else await step('network_on');
    }
    toast('Kịch bản đã hoàn thành. Xem nhật ký để kiểm tra bằng chứng.');
  }catch(err){toast('Kịch bản dừng: '+err.message,true)}
  finally{setBusy(false);updateEvents();updateHistory()}
}
$('demoForm').addEventListener('submit', async event => {
  event.preventDefault();
  if(busy)return;
  const button = event.currentTarget.querySelector('button');
  setBusy(true);button.disabled = true;
  $('demoReply').textContent = 'Đang chờ ACK và telemetry từ ESP32…';
  try {
    const action = $('demoText').value.trim().toUpperCase();
    const response = await fetchJson('/api/command', {
      method:'POST', headers:{'Content-Type':'application/json', 'X-Demo-Token':token},
      body:JSON.stringify({action})
    });
    $('demoReply').textContent = response.ack.status + ' · ' + response.ack.command_id + ' · seq ' + response.ack.seq;
    render(response.state);
  } catch (error) { $('demoReply').textContent = error.message; }
  finally { setBusy(false);button.disabled = false;if(current)render(current); }
});
function render(data){
  if(!data)return;
  const merged=mergeIncomingDashboardState(current,data);
  if(!merged || merged===current)return;
  const prev=current?.physical;
  data=merged;
  const next=data.physical;
  const tr=data.transport, remote=tr.kind==='MQTT_DEVICE'||tr.kind==='WOKWI_SERIAL';
  if(remote){
    const serial=tr.kind==='WOKWI_SERIAL';
    if(serial){
      $('mqttConnection').textContent='SERIAL RFC2217';
      $('deviceConnection').textContent=tr.device_online?'WOKWI ONLINE':'WOKWI OFFLINE';
      $('transportStatus').textContent=tr.stale?'SERIAL · STALE':'SERIAL · LIVE';
      $('dataQuality').textContent=tr.stale?'STALE':'FRESH';
      $('sceneHint').textContent=`${tr.device_id||'ESP32-WOKWI'} · telemetry ${tr.telemetry_age??'—'} s`;
      $('networkToggle').hidden=true;
      $('faultToggle').closest('.control-section').hidden=true;
      document.querySelector('[data-scenario]').closest('.control-section').hidden=true;
      $('inspectorTools').hidden=false;
      $('busTag').textContent='WOKWI RFC2217';
      $('heartbeatSummary').textContent=`ESP32 ${tr.device_online?'ONLINE':'OFFLINE'} · PONG nhận gần nhất: ${ict(tr.last_heartbeat)}`;
    } else {
    $('mqttConnection').textContent=tr.external_mqtt_connected?'BROKER ONLINE':'BROKER OFFLINE';
    $('deviceConnection').textContent=tr.device_online?'SIM ONLINE':'SIM OFFLINE';
    $('transportStatus').textContent=tr.stale?'MQTT · STALE':'MQTT · LIVE';
    $('dataQuality').textContent=tr.stale?'STALE':'FRESH';
    $('sceneHint').textContent=`${tr.device_id} · telemetry ${tr.telemetry_age??'—'} s`;
    $('networkToggle').hidden=true;
    document.querySelector('[data-scenario]').closest('.control-section').hidden=true;
    $('inspectorTools').hidden=false;
    $('busTag').textContent=$('mqttConnection').textContent;
    $('heartbeatSummary').textContent=`Simulator ${tr.device_online?'ONLINE':'OFFLINE'} · Heartbeat nhận gần nhất: ${ict(tr.last_heartbeat)}`;
    inspectorMessages=data.topic_messages;
    refreshInspector();
    }
    inspectorMessages=data.topic_messages;
    refreshInspector();
    if(!data.physical){
      current=data;
      renderWokwiSync(data);
      scene.setState(null);
      $('sceneHint').textContent+=' · Đang chờ snapshot thiết bị';
      for(const id of ['metricCapacity','metricReserved','metricOccupied','metricAvailable','entryStatus','exitStatus'])$(id).textContent='—';
      $('sensorGrid').replaceChildren();$('slotControls').replaceChildren();
      for(const id of Object.keys(stateAction)) $(id).disabled=true;
      return;
    }
  }
  current=data;
  renderWokwiSync(data);
  const virtual = tr.kind==='WOKWI_SERIAL' && !!next?.demo;
  $('demoConsole').hidden=!virtual;
  if(virtual){
    $('wokwiSyncPanel').hidden=true;
    $('demoState').textContent=next.demo.status+' · '+(next.demo.command||'')+' · seq '+next.seq+(tr.stale?' · STALE':'');
  }
  for(const id of ['arrive','slotControls','crossExit']) $(id).closest('.control-section').hidden=virtual;
  if(!prev || prev.run_id!==next.run_id || prev.seq!==next.seq){updateEvents();updateHistory()}
  const p=data.physical,r=data.reported||p,network=data.transport.network_online;
  const guide=$('serialGuide');
  if(guide){ guide.hidden=virtual || tr.kind!=='WOKWI_SERIAL';
    if(!guide.hidden)guide.textContent=serialNextStep(p,tr.stale,tr.kind==='MQTT_DEVICE'); }
  scene.setState(p);
  for(const [id,val] of Object.entries({metricCapacity:r.counts.capacity,metricOccupied:r.counts.occupied,metricReserved:r.counts.reserved,metricAvailable:r.counts.admittable,enteredCount:r.entered,exitedCount:r.exited,deniedCount:r.denied_count})){$(id).innerHTML=id.startsWith('metric')?`${val} <small>${id==='metricCapacity'?'ô':'xe'}</small>`:String(val)}
  $('capacityText').textContent=!network?'Dữ liệu dashboard đã cũ':p.sensor_faults.length?'Tạm ngưng do lỗi sensor':r.counts.admittable===0?'Hết sức chứa':'Sẵn sàng tiếp nhận';
  $('capacityText').textContent+=` · Sau giữ chỗ: ${r.counts.available}`;
  if(!remote)$('transportStatus').textContent=network?'● DEVICE ONLINE':'● DEVICE OFFLINE';
  $('transportStatus').style.color=network?'#5bdfb9':'#ffa982';
  if(!remote)$('deviceConnection').textContent=network?'ONLINE':'OFFLINE';$('deviceConnection').style.color=(remote?tr.device_online:network)?'#59dcb8':'#ffae83';
  if(!remote)$('mqttConnection').textContent=data.transport.external_mqtt_connected?'MQTT THẬT':'PUB/SUB ẢO';
  $('dataQuality').textContent=data.transport.stale?'STALE':'FRESH';$('dataQuality').style.color=data.transport.stale?'#ffae83':'#59dcb8';
  if(!remote)$('busTag').textContent=data.transport.external_mqtt_connected?'MQTT + BUS':'LOCAL BUS';
  document.querySelector('.viewport-panel').classList.toggle('stale',!network);
  const s=r.sensors;
  const select=$('faultSensor');
  if(select.options.length!==Object.keys(s).length){const selected=select.value;select.replaceChildren(...Object.keys(s).map(id=>new Option(id,id)));select.value=selected in s?selected:Object.keys(s)[0]}
  document.querySelector('.metric-note').textContent=Object.keys(r.slots).join(' · ');
  $('sensorGrid').innerHTML=Object.keys(s).map(k=>{const v=s[k],active=sensorDetected(v),kind=v===null?'error':active?'active':'',label=v===null?'LỖI / ?':active?'PHÁT HIỆN':'KHÔNG CÓ XE';return `<div class="sensor ${kind}"><span class="sensor-id">${k}</span><span class="sensor-value">${label}</span></div>`}).join('');
  const gate=(id,g)=>{$(id+'Status').textContent=g.state==='OPEN'?'ĐANG MỞ':'ĐÓNG';$(id+'Status').style.color=g.state==='OPEN'?'#6de7c7':'#deeaf1';$(id+'Vehicle').textContent=g.car||'—'};
  gate('entry',r.entry);gate('exit',r.exit);
  const slots=p.slots;
  const serialMode=tr.kind==='WOKWI_SERIAL';
  const gpioMode=serialMode || p.mode==='WOKWI_MQTT_DEVICE';
  $('slotControls').innerHTML=Object.keys(slots).map(id=>{
    const occupied=!!slots[id],fault=p.sensor_faults.includes('IR_'+id);
    const physical=gpioMode ? serialSlotControl(p,id,tr.kind==='MQTT_DEVICE') : null;
    const disabled=busy||fault||(gpioMode?(physical.disabled||tr.stale):(!occupied&&!p.pending.length)||(occupied&&!!p.exit.car));
    let label=occupied?'Cho ra':'Đỗ xe';
    if(gpioMode){
      label=physical.label;
      if(!serialMode && !physical.action)label=occupied?'Xe rời ô':'Xe đến ô';
    }
    return `<div class="slot-item ${occupied?'occupied':''} ${fault?'faulty':''}"><span class="slot-name">${id}</span><span class="slot-state">${fault?'CẢM BIẾN LỖI':occupied?'CÓ XE':'TRỐNG'}</span><button data-slot="${id}" ${disabled?'disabled':''}>${label}</button></div>`;
  }).join('');
  $('slotControls').querySelectorAll('button[data-slot]').forEach(el=>el.addEventListener('click',()=>{
    const slot=el.dataset.slot;
    if(gpioMode){const action=serialSlotControl(p,slot);if(action.action&&!action.disabled)execute(action.action,{slot});}
    else execute(slots[slot]?'leave':'park',{slot});
  }));
  const slotHint=document.querySelector('.section-note');
  if(slotHint)slotHint.textContent=gpioMode
    ? tr.kind==='MQTT_DEVICE'
      ? 'WOKWI: chỉnh khoảng cách HC-SR04 P1–P6. Chỗ trống chỉ đổi khi cảm biến xác nhận; xe rời ô cần OUT_A phát hiện trước khi gửi lệnh Cho ra cổng.'
      : 'WOKWI: điều chỉnh switch P1–P6 trong sơ đồ. Cho xe rời ô, đưa xe tới OUT_A, rồi bấm Cho ra cổng.'
    : 'Chỉ xe đã qua cổng mới được đỗ; mỗi ô chứa tối đa một xe.';
  $('faultToggle').textContent=p.sensor_faults.includes($('faultSensor').value)?'Khôi phục':'Gây lỗi';
  $('networkToggle').textContent=network?'Ngắt đường truyền thiết bị':'Phục hồi đường truyền';
  // Disable only commands that violate the state machine; the server still checks every guard.
  const gateDisabled=gpioMode ? serialGateButtons(p) : {
    arrive:!!p.entry.car, crossEntry:!p.entry.A,clearEntry:!p.entry.B,crossExit:!p.exit.A,clearExit:!p.exit.B
  };
  for(const [id,disable] of Object.entries(gateDisabled)) $(id).disabled=busy||disable||(gpioMode&&tr.stale);
  if(gpioMode){
    $('arrive').title='Cho IN_A phát hiện xe và giữ IN_B trống.';
    $('crossEntry').title='Cho xe rời IN_A và tới IN_B, sau đó xác nhận.';
    $('clearEntry').title='Cho xe rời IN_B trước khi đóng barie.';
    $('crossExit').title='Cho xe rời OUT_A và tới OUT_B, sau đó xác nhận.';
    $('clearExit').title='Cho xe rời OUT_B trước khi đóng barie.';
  }
  const messages=data.topic_messages||[];
  if(!remote)$('messageLog').innerHTML=messages.length?messages.slice(0,8).map(x=>`<div class="message-item"><code>${escapeHtml(x.topic)}</code><span>${escapeHtml(ict(x.at))} UTC · seq #${escapeHtml(x.payload.seq??'—')} · ${x.retain?'RETAINED':'MESSAGE'}</span></div>`).join(''):'<div class="empty">Chưa có gói dữ liệu</div>';
  if(!remote)$('sceneHint').textContent=p.sensor_faults.length?'Chú ý: cảm biến đang lỗi. Controller từ chối nhận xe mới.':!network?'Điều khiển tại chỗ vẫn chạy, nhưng Dashboard đang hiển thị dữ liệu cũ.':'Chọn ô các vị trí đỗ trên mô hình hoặc sử dụng bảng điều khiển bên phải.';
}
let eventRequest=0, historyRequest=0;
async function updateEvents(){const id=++eventRequest;try{const data=await fetchJson('/api/events?limit=22');if(id!==eventRequest)return;$('eventLog').innerHTML=data.length?data.map(x=>`<div class="event ${x.accepted?'':'denied'}"><time>${escapeHtml(ict(x.at))}</time><span>${escapeHtml(x.description)}</span></div>`).join(''):'<div class="empty">Chưa có sự kiện</div>'}catch(err){console.warn('Could not load event historian',err)}}
async function updateHistory(){
  const id=++historyRequest;
  try{
    const data=(await fetchJson('/api/telemetry?limit=75')).filter(x=>x.topic?.endsWith('/telemetry')).reverse();
    if(id!==historyRequest)return;
    const canvas=$('historyChart');if(!canvas)return;
    const r=canvas.getBoundingClientRect(),dpr=Math.min(devicePixelRatio||1,2);
    const w=Math.max(350,r.width),h=Math.max(140,r.height);canvas.width=w*dpr;canvas.height=h*dpr;
    const c=canvas.getContext('2d');c.scale(dpr,dpr);c.clearRect(0,0,w,h);
    const l=37,t=12,right=w-17,bottom=h-27,plotH=bottom-t;
    c.font='11px system-ui';c.textBaseline='middle';c.textAlign='right';
    const capacity=current?.reported?.counts.capacity||1;
    for(let n=0;n<=capacity;n++){
      const y=bottom-n/capacity*plotH;c.beginPath();c.setLineDash(n? [3,5]:[]);c.strokeStyle='#284158';c.moveTo(l,y);c.lineTo(right,y);c.stroke();
      c.fillStyle='#68889b';c.fillText(String(n),l-11,y);
    }c.setLineDash([]);
    if(!data.length){c.fillStyle='#86a6b5';c.textAlign='center';c.fillText('Chưa có snapshot telemetry',w/2,h/2);return}
    const x=i=>l+(right-l)*(data.length===1?.5:i/(data.length-1));
    const y=v=>bottom-Math.max(0,Math.min(capacity,v))/capacity*plotH;
    function line(key,color){
      c.beginPath();data.forEach((v,i)=>{const yy=y(v.payload.counts?.[key]??0),xx=x(i);i?c.lineTo(xx,yy):c.moveTo(xx,yy)});
      c.strokeStyle=color;c.lineWidth=2.6;c.lineJoin='round';c.stroke();
      for(let i=0;i<data.length;i++)if(i===data.length-1||data.length<18){c.beginPath();c.arc(x(i),y(data[i].payload.counts?.[key]??0),3.2,0,Math.PI*2);c.fillStyle=color;c.fill()}
    }
    line('occupied','#45b7ed');line('reserved','#ae97f6');
    c.font='10px system-ui';c.textAlign='left';c.fillStyle='#849db1';c.fillText('Bản ghi '+data.length,l,bottom+17);
    c.textAlign='right';c.fillText('Mới nhất · '+ict(data.at(-1)?.at),right,bottom+17);
  }catch(err){console.warn('Chart telemetry unavailable',err)}
}

function attach(){
  $('logFilter').onchange=refreshInspector;
  const modes=[$('compactView'),$('rawView')];
  for(const button of modes)button.onclick=()=>{
    for(const mode of modes)mode.setAttribute('aria-pressed',String(mode===button));
    refreshInspector();
  };
  for(const [id,action] of Object.entries(stateAction))$(id).addEventListener('click',()=>execute(action));
  $('faultToggle').addEventListener('click',()=>{if(!current)return;const sensor=$('faultSensor').value,restore=current.physical.sensor_faults.includes(sensor);execute(restore?'sensor_restore':'sensor_fault',{sensor})});
  $('faultSensor').addEventListener('change',()=>{if(current)$('faultToggle').textContent=current.physical.sensor_faults.includes($('faultSensor').value)?'Khôi phục':'Gây lỗi'});
  $('networkToggle').addEventListener('click',()=>execute(current?.physical.network_online?'network_off':'network_on'));
  $('reset').addEventListener('click',()=>{if(window.confirm('Khởi tạo phiên mới? Nhật ký lịch sử SQLite vẫn được giữ lại.'))execute('reset')});
  document.querySelectorAll('[data-scenario]').forEach(el=>el.addEventListener('click',()=>scenario(el.dataset.scenario)));
  $('cameraReset').onclick=()=>scene.cameraReset();$('zoomIn').onclick=()=>scene.zoomBy(1.18);$('zoomOut').onclick=()=>scene.zoomBy(.85);
  $('refreshEvents').onclick=updateEvents;
}
function connect(){
  const url=(location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws';
  const ws=socket=new WebSocket(url);
  socket.onopen=()=>fetchJson('/api/state').then(render).catch(()=>{});
  socket.onmessage=e=>{if(socket!==ws)return;try{const message=JSON.parse(e.data);if(message.data)render(message.data);if(message.result?.accepted===false)toast(message.result.description,true)}catch(err){console.error('Invalid realtime packet',err)}};
  socket.onclose=()=>{if(socket!==ws)return;socket=null;
    $('transportStatus').textContent='WS GIÁN ĐOẠN · ĐANG THỬ API';
    setTimeout(connect,3000)};
  socket.onerror=()=>ws.close();
}
attach();
fetchJson('/api/state').then(render).catch(e=>{showBackendDisconnected();toast('Không tải được trạng thái: '+e.message,true)});
connect();
setInterval(()=>{$('clock').textContent=new Intl.DateTimeFormat('vi-VN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(new Date())},1000);
setInterval(()=>{if(!socket||socket.readyState!==WebSocket.OPEN)fetchJson('/api/state').then(render).catch(showBackendDisconnected)},6000);

window.addEventListener("resize",()=>{updateHistory()});
