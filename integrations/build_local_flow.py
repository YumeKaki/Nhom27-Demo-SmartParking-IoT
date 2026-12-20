"""Regenerate the read-only Node-RED flow from the central Python layout."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from iot_core.layout import metadata
def build():
    layout=metadata()
    validation = "const layout="+json.dumps(layout)+";\n"+r"""
const r=msg.payload,s=r?.snapshot,c=s?.counts;
const uuid=x=>typeof x==='string' && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(x);
const nn=x=>Number.isSafeInteger(x)&&x>=0;
const same=(a,b)=>Array.isArray(a)&&a.length===b.length&&b.every(x=>a.includes(x));
if(!uuid(r?.session)||!uuid(s?.run_id)||!nn(s.seq)||s.schema_version!==layout.schema_version||s.layout_id!==layout.layout_id||
 s.device_id!=='ESP32-SIM-01'||r.result?.seq!==s.seq||r.result?.run_id!==s.run_id||
 !same(Object.keys(s.slots||{}),layout.slots)||!same(Object.keys(s.sensors||{}),layout.sensors)||
 !layout.sensors.every(k=>[0,1,null].includes(s.sensors[k]))||!Array.isArray(s.pending)||
 !Array.isArray(s.sensor_faults)||!s.sensor_faults.every(k=>layout.sensors.includes(k))||
 !c||c.capacity!==layout.capacity||![c.occupied,c.reserved,c.available,c.physically_free,c.admittable].every(nn)||
 c.occupied!==Object.values(s.slots).filter(x=>x!==null).length||
 c.reserved!==s.pending.length+Number(!!s.entry?.car)||c.occupied+c.reserved+c.available!==c.capacity||
 c.physically_free!==c.capacity-c.occupied||c.admittable!==(s.sensor_faults.length?0:c.available)||
 !['entry','exit'].every(g=>['OPEN','CLOSED'].includes(s[g]?.state))){
 global.set('rejected',(global.get('rejected')||0)+1);return null;
}
const active=[...Object.values(s.slots).filter(Boolean),...s.pending,...['entry','exit'].map(g=>s[g].car).filter(Boolean)];
if(new Set(active).size!==active.length || !s.cars ||
 !layout.slots.every(slot=>s.slots[slot]===null||(s.cars[s.slots[slot]]?.status==='PARKED'&&s.cars[s.slots[slot]]?.slot===slot))||
 !s.pending.every(cid=>s.cars[cid]?.status==='ADMITTED')||
 !['entry','exit'].every(g=>(s[g].state==='CLOSED')===(s[g].car===null)&&(!s[g].car||s.cars[s[g].car]?.status===(g==='entry'?'ENTRY_PENDING':'EXITING')))||
 Object.entries(s.cars).filter(([cid,car])=>['PARKED','ADMITTED','ENTRY_PENDING','EXITING'].includes(car.status)).some(([cid])=>!active.includes(cid)))return null;
const expected={};
for(const slot of layout.slots)expected['IR_'+slot]=Number(s.slots[slot]!==null);
for(const [g,p] of [['entry','IN'],['exit','OUT']])for(const beam of ['A','B']){
 if(typeof s[g][beam]!=='boolean')return null;expected[p+'_'+beam]=Number(s[g][beam]);
}
for(const fault of s.sensor_faults)expected[fault]=null;
if(layout.sensors.some(k=>expected[k]!==s.sensors[k]))return null;
const previous=global.get('latest');
if(previous && (s.seq<previous.snapshot.seq||(s.seq===previous.snapshot.seq&&s.run_id!==previous.snapshot.run_id)))return null;
const canonical=x=>JSON.stringify(x,(k,v)=>k==='generated_at'?undefined:v);
if(previous && s.seq===previous.snapshot.seq && canonical(s)!==canonical(previous.snapshot))return null;
const changed=!previous||s.seq!==previous.snapshot.seq;
global.set('latest',{snapshot:s,session:r.session,received_at:Date.now(),retained:!!msg.retain});
if(!changed)return null;
const history=global.get('events')||[];
// First retained snapshot is a baseline, not a newly executed command.
if(previous){history.unshift({run_id:s.run_id,seq:s.seq,action:r.result.action,description:r.result.description});history.splice(30);}
global.set('events',history);
msg.payload={source:'validated device MQTT observer',run_id:s.run_id,seq:s.seq,slots:s.slots,counts:c,baseline:!previous};return msg;
"""
    flow=[dict(id='localtab',type='tab',label='Local V3 · read-only observer',info='No command output, no FSM. FastAPI remains dashboard source.'),
      dict(id='localbroker',type='mqtt-broker',name='Loopback Mosquitto',broker='127.0.0.1',port='${MQTT_PORT}',clientid='smartpark-nodered-${PARKING_OBSERVER_ID}',usetls=False,protocolVersion='4',cleansession=True,keepalive='10',autoConnect=True),
      dict(id='tele',type='mqtt in',z='localtab',name='V2 telemetry',topic='smartparking/v2/ESP32-SIM-01/telemetry',qos='1',datatype='json',broker='localbroker',x=140,y=80,wires=[['validate']]),
      dict(id='validate',type='function',z='localtab',name='Schema + invariant + version validation',func=validation,outputs=1,x=430,y=80,wires=[['readmodel']]),
      dict(id='readmodel',type='debug',z='localtab',name='P1–P6 / counts / run / seq',active=True,tosidebar=True,console=False,complete='payload',targetType='msg',x=760,y=80,wires=[]),
      dict(id='heartbeat',type='mqtt in',z='localtab',name='Live heartbeat (not retained)',topic='smartparking/v2/ESP32-SIM-01/heartbeat',qos='1',datatype='json',broker='localbroker',x=150,y=150,wires=[['presence']]),
      dict(id='presence',type='function',z='localtab',name='Observer freshness',func="if(!msg.retain && typeof msg.payload?.session==='string')global.set('beat',{session:msg.payload.session,at:Date.now()});return null;",outputs=1,x=440,y=150,wires=[[]]),
      dict(id='status',type='status',z='localtab',scope=['tele'],x=150,y=210,wires=[['connection']]),
      dict(id='connection',type='function',z='localtab',name='Broker connection',func="global.set('broker_connected',msg.status?.text==='node-red:common.status.connected');return null;",outputs=1,x=450,y=210,wires=[[]]),
      dict(id='http',type='http in',z='localtab',name='Read-only observer evidence',url='/parking/v3/latest',method='get',upload=False,x=160,y=290,wires=[['snapshot']]),
      dict(id='snapshot',type='function',z='localtab',name='Read model (never drives parking)',func="const latest=global.get('latest')||null,beat=global.get('beat'),broker=!!global.get('broker_connected');msg.payload={source:'Node-RED observer; not backend commit confirmation',latest,broker_connected:broker,stale:!broker||!latest||!beat||beat.session!==latest.session||Date.now()-beat.at>7000||Date.now()-latest.received_at>7000,events:global.get('events')||[],rejected:global.get('rejected')||0};return msg;",outputs=1,x=460,y=290,wires=[['response']]),
      dict(id='response',type='http response',z='localtab',name='JSON',statusCode='',headers={'content-type':'application/json'},x=760,y=290,wires=[])]
    return flow
if __name__=='__main__':
    (ROOT/'integrations/node-red-v2-local.json').write_text(json.dumps(build(),ensure_ascii=False,indent=2),encoding='utf-8')
