import copy, hashlib, json, sqlite3, time
from uuid import uuid4
import pytest
from tools.simulators.device_simulator import Device
from iot_core.domain import ParkingController, DomainError
from iot_core.layout import SLOTS, SENSORS, SCHEMA_VERSION
from iot_core.device_wire import Envelope
from iot_core.device_adapter import validate_report
from iot_core.storage import Storage
from tools.maintenance.migrate_six_slots import migrate

def apply(d,action,**kw):
    st=d.fsm.state
    return d.apply(Envelope(command_id=uuid4(),session=d.session,run_id=st['run_id'],seq=st['seq'],expires=time.time()+8,action=action,**kw))
def enter(d,slot):
    for action in ('arrive','cross_entry','clear_entry'):apply(d,action)
    apply(d,'park',slot=slot)
def test_six_slots_device_round_trip_restart_and_seventh_denial(tmp_path):
    path=tmp_path/'device.db';d=Device(str(path))
    for i,slot in enumerate(SLOTS,1):
        enter(d,slot)
        s,_=validate_report(d.report());assert s['counts']['occupied']==i
    apply(d,'arrive');assert d.result['reason']=='PARKING_FULL'
    assert d.fsm.snapshot()['counts']['available']==0
    old=d.fsm.state;d.db.close();d=Device(str(path));assert d.fsm.state==old
    for slot in SLOTS:
        for action in ('leave','cross_exit','clear_exit'):apply(d,action,**({'slot':slot} if action=='leave' else {}))
        s,_=validate_report(d.report());assert s['slots'][slot] is None
    assert s['counts']['occupied']==s['counts']['reserved']==0
    assert s['counts']['available']==len(SLOTS)
    d.db.close()

def test_last_reservation_no_double_ownership_and_fault(tmp_path):
    d=Device(str(tmp_path/'device.db'))
    for slot in SLOTS[:-1]:enter(d,slot)
    apply(d,'arrive');st=d.fsm.state
    assert d.fsm.snapshot()['counts']['available']==0
    with pytest.raises(DomainError):apply(d,'arrive')
    assert d.fsm.state==st
    apply(d,'cross_entry');apply(d,'clear_entry')
    apply(d,'arrive');assert not d.result['accepted']
    apply(d,'sensor_fault',sensor='IR_'+SLOTS[-1]);st=d.fsm.state
    with pytest.raises(DomainError):apply(d,'park',slot=SLOTS[-1])
    assert d.fsm.state==st
    apply(d,'sensor_restore',sensor='IR_'+SLOTS[-1]);apply(d,'park',slot=SLOTS[-1])
    st=d.fsm.state
    with pytest.raises(DomainError):apply(d,'park',slot=SLOTS[-1])
    assert d.fsm.state==st
    d.db.close()

def test_sqlite_rollback_preserves_fsm_and_receipt(tmp_path):
    d=Device(str(tmp_path/'device.db'));before=d.fsm.state
    d.db.con.execute("CREATE TRIGGER fail BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'test disk'); END")
    with pytest.raises(sqlite3.Error):apply(d,'arrive')
    assert d.fsm.state==before==d.db.load_state()
    assert len(d.db.events())==1
    d.db.close()

def test_migration_copy_preserves_source_history_and_rejects_implicit(tmp_path):
    src=tmp_path/'old.db';dst=tmp_path/'six.db'
    c=ParkingController();c.execute('arrive');c.execute('cross_entry');c.execute('clear_entry');c.execute('park',slot='P1')
    old=c.state;old['slots']={k:v for k,v in old['slots'].items() if k in ('P1','P2','P3')}
    old.pop('schema_version');old.pop('layout_id')
    db=Storage(str(src));db.save(old,dict(seq=old['seq'],action='park',description='legacy',accepted=True),None);db.close()
    before=hashlib.sha256(src.read_bytes()).hexdigest()
    with pytest.raises(AssertionError):ParkingController(old)
    state=migrate(src,dst)
    assert hashlib.sha256(src.read_bytes()).hexdigest()==before
    assert state['slots']['P1']==old['slots']['P1'] and state['seq']>old['seq']
    d=Device(str(dst));validate_report(d.report());assert len(d.db.events())==2;d.db.close()
    with pytest.raises(ValueError):migrate(src,src)
    with pytest.raises(ValueError):migrate(src,dst)

@pytest.mark.parametrize('kind',['old_schema','double_reservation','orphan_car','missing_slot','wrong_count','wrong_sensor'])
def test_producer_consumer_contract_rejects_corruption(tmp_path,kind):
    d=Device(str(tmp_path/'d.db'));apply(d,'arrive');apply(d,'cross_entry');apply(d,'clear_entry')
    report=d.report();s=report['snapshot']
    if kind=='old_schema':s['schema_version']=2
    if kind=='double_reservation':s['pending']*=2;s['counts']=ParkingController.counts(s)
    if kind=='orphan_car':s['pending']=[];s['counts']=ParkingController.counts(s)
    if kind=='missing_slot':s['slots'].pop(SLOTS[-1])
    if kind=='wrong_count':s['counts']['available']+=1
    if kind=='wrong_sensor':s['sensors']['IR_P1']=1
    with pytest.raises((ValueError,AssertionError)):validate_report(report)
    d.db.close()

def test_device_exclusive_ownership_and_legacy_db_guard(tmp_path):
    path=tmp_path/'device.db';d=Device(str(path))
    with pytest.raises(RuntimeError,match='Another authoritative'):Device(str(path))
    d.db.close();d=Device(str(path));d.db.close()
    with sqlite3.connect(path) as con:
        old=json.loads(con.execute('SELECT document FROM device_state').fetchone()[0]);old.pop('schema_version')
        con.execute('UPDATE device_state SET document=?',(json.dumps(old),))
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='explicit copy migration'):Device(str(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before
