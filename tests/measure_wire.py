"""Measure V2 payload bytes produced by the current simulator for a documented sequence."""
import json
from pathlib import Path
import sys
import time
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.simulators.device_simulator import Device
from iot_core.device_wire import Envelope
from iot_core.domain import now, SLOTS


def main():
    d=Device(":memory:")
    sizes={}
    def measure(name,data):
        sizes.setdefault(name,[]).append(len(json.dumps(data,ensure_ascii=False).encode()))
    try:
        measure("status",{"online":True,"session":d.session})
        measure("heartbeat",{"session":d.session,"at":now()})
        measure("telemetry",d.report())
        for slot in SLOTS:
            for action in ("arrive","cross_entry","clear_entry","park"):
                snap=d.fsm.state
                command=Envelope(command_id=uuid4(),session=d.session,run_id=snap["run_id"],
                                 seq=snap["seq"],expires=time.time()+5,action=action,
                                 slot=slot if action=="park" else None)
                measure("command",command.model_dump(mode="json"))
                measure("ack",{**d.apply(command),"session":d.session})
                measure("telemetry",d.report())
        for name,values in sizes.items():
            print(name,len(values),"samples,",min(values),"..",max(values),"UTF-8 bytes")
        base="smartparking/probe/"+"x"*32
        connect_bound = 5+10+2+len('parking-esp-'+('f'*16))+2+128+2+256
        assert connect_bound <= 512
        print('probe CONNECT conservative bound',connect_bound,'buffer',512)
        for suffix,body in (("ready",dict(v=1,boot="a"*16)),
                ("challenge",dict(v=1,boot="a"*16,id="b"*16)),("reply",dict(v=1,boot="a"*16,id="b"*16))):
            payload=json.dumps(body,separators=(",",":")).encode()
            size=5+2+len(base+"/"+suffix)+(2 if suffix=="challenge" else 0)+len(payload)
            assert size <= 512
            print("probe",suffix,"payload",len(payload),"conservative packet bound",size,"buffer",512)
    finally:
        d.db.close()


if __name__=="__main__":
    main()
