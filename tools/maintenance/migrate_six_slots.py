"""Explicit copy migration. Never modifies the source SQLite database."""
import argparse, json, sqlite3
from pathlib import Path
from uuid import uuid4
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from iot_core.domain import ParkingController, now
from iot_core.layout import SCHEMA_VERSION, LAYOUT_ID, SLOTS

def migrate(source, output):
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output or output.exists():
        raise ValueError("Output must be a NEW path; source is never modified")
    if not source.is_file():
        raise ValueError("Source does not exist")
    with sqlite3.connect(source.as_uri()+"?mode=ro", uri=True) as src:
        row = src.execute("SELECT document FROM device_state WHERE id=1").fetchone()
        if not row: raise ValueError("No durable device state to migrate")
        old = json.loads(row[0])
        if set(old.get("slots",{})) != {"P1","P2","P3"}:
            raise ValueError("Expected legacy three-slot database")
        # Snapshot read models cannot be migrated as controller state.
        if "next_car" not in old: raise ValueError("Migrate DEVICE DB only; create a new server historian")
        if sum(v is not None for v in old['slots'].values())+len(old['pending'])+int(old['entry']['car'] is not None)>len(old['slots']):
            raise ValueError("Legacy state already overbooked; reconciliation required")
        state = {**old, "slots":{**old["slots"],**{s:None for s in SLOTS if s not in old["slots"]}},
                 "schema_version":SCHEMA_VERSION,"layout_id":LAYOUT_ID,
                 "seq":old["seq"]+1,"run_id":str(uuid4())}
        ParkingController(state) # Validate BEFORE creating output
        output.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(output) as dst:
            src.backup(dst)
            with dst:
                dst.execute("UPDATE device_state SET document=? WHERE id=1",(json.dumps(state),))
                event=dict(action="boot",accepted=True,description="Explicit 3→6 copy migration",seq=state["seq"],run_id=state["run_id"])
                dst.execute("INSERT INTO events(at,seq,action,description,accepted,detail) VALUES(?,?,?,?,?,?)",
                            (now(),state["seq"],"boot",event["description"],1,json.dumps(event)))
                dst.execute("PRAGMA user_version=3")
    return state
if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("source");p.add_argument("output")
    a=p.parse_args(); s=migrate(a.source,a.output);print("MIGRATED COPY",s["run_id"],s["seq"])
