"""All assertions are executable and deterministic; no simulated success claims."""
import pytest
from iot_core.domain import ParkingController, DomainError, SLOTS


def act(c, action, **kw): return c.execute(action, **kw)

def full_entry(c, slot):
    a=act(c,"arrive")
    assert a["accepted"]
    assert c.snapshot()["entry"]["state"]=="OPEN"
    act(c,"cross_entry")
    assert c.snapshot()["entry"]["B"]
    act(c,"clear_entry")
    act(c,"park",slot=slot)
    assert c.snapshot()["slots"][slot]==a["car"]
    return a["car"]


def full_exit(c,slot):
    vehicle=c.snapshot()["slots"][slot]
    act(c,"leave",slot=slot)
    assert c.snapshot()["exit"]["A"]
    act(c,"cross_exit")
    assert c.snapshot()["exit"]["B"]
    act(c,"clear_exit")
    assert c.snapshot()["cars"][vehicle]["status"]=="EXITED"


def test_reservation_prevents_overbooking():
    c=ParkingController()

    for slot in SLOTS[:-1]:full_entry(c,slot)
    act(c,'arrive')
    assert c.snapshot()["counts"]=={'capacity':len(SLOTS),'occupied':len(SLOTS)-1,'physically_free':1,'reserved':1,'available':0,'admittable':0}
    act(c,'cross_entry');act(c,'clear_entry')
    with pytest.raises(DomainError):act(c,'park',slot='P1')
    act(c,'park',slot=SLOTS[-1])
    denied=act(c,'arrive')
    assert not denied['accepted'] and denied['reason']=='PARKING_FULL'
    assert c.snapshot()['entry']['state']=='CLOSED'
    assert c.snapshot()['counts']['occupied']==len(SLOTS)


def test_fsm_rejects_wrong_order_without_mutation():
    c=ParkingController()
    before=c.snapshot()['seq']
    with pytest.raises(DomainError):act(c,'clear_entry')
    assert c.snapshot()['seq']==before
    act(c,'arrive');before=c.state
    with pytest.raises(DomainError):act(c,'clear_entry')
    assert c.state==before
    act(c,'cross_entry');act(c,'clear_entry')
    with pytest.raises(DomainError):act(c,'clear_entry')
    assert c.snapshot()['counts']['reserved']==1


def test_exit_remains_possible_when_full():
    c=ParkingController()
    for slot in SLOTS:full_entry(c,slot)
    assert c.snapshot()['counts']['admittable']==0
    full_exit(c,'P1')
    assert c.snapshot()['counts']['admittable']==1
    assert c.snapshot()['exited']==1


def test_fault_blocks_entry_but_not_exit():
    c=ParkingController();full_entry(c,'P1')
    act(c,'sensor_fault',sensor='IR_P2')
    assert c.snapshot()['sensors']['IR_P2'] is None
    denied=act(c,'arrive')
    assert denied['reason']=='SENSOR_UNCERTAIN'
    full_exit(c,'P1')
    act(c,'sensor_restore',sensor='IR_P2')
    assert act(c,'arrive')['accepted']


def test_disconnect_does_not_stop_local_controller():
    c=ParkingController();act(c,'network_off')
    assert not c.snapshot()['network_online']
    full_entry(c,'P1')
    assert c.snapshot()['counts']['occupied']==1
    act(c,'network_on')
    assert c.snapshot()['network_online']


def test_gate_close_only_after_clear_and_independence():
    c=ParkingController();full_entry(c,'P1')
    act(c,'leave',slot='P1')
    assert c.snapshot()['exit']['state']=='OPEN'
    assert c.snapshot()['entry']['state']=='CLOSED'
    with pytest.raises(DomainError):act(c,'clear_exit')
    assert c.snapshot()['exit']['state']=='OPEN'
    act(c,'cross_exit');act(c,'clear_exit')
    assert c.snapshot()['exit']['state']=='CLOSED'


def test_unknown_sensor_and_slot_are_rejected():
    c=ParkingController()
    with pytest.raises(DomainError):act(c,'sensor_fault',sensor='NOT_A_SENSOR')
    with pytest.raises(DomainError):act(c,'park',slot='P999')


def test_reset_separates_sessions_and_keeps_seq_monotonic():
    c=ParkingController();act(c,'arrive');snap=c.snapshot()
    act(c,'reset');new=c.snapshot()
    assert new['run_id']!=snap['run_id']
    assert new['seq']>snap['seq']
    assert new['counts']['admittable']==len(SLOTS)


def test_sensor_fault_does_not_close_gate_unsafely():
    c=ParkingController()
    act(c,'arrive')
    act(c,'cross_entry')
    act(c,'sensor_fault',sensor='IN_B')
    previous=c.state
    with pytest.raises(DomainError):act(c,'clear_entry')
    assert c.state==previous
    assert c.snapshot()['entry']['state']=='OPEN'
    act(c,'sensor_restore',sensor='IN_B')
    act(c,'clear_entry')
    assert c.snapshot()['entry']['state']=='CLOSED'


def test_simulated_slot_switch_is_a_device_observation_not_a_command():
    c=ParkingController()
    occupied=c.observe_sensor('IR_P1',True)
    snap=c.snapshot()
    assert occupied['action']=='sensor_presence'
    assert snap['slots']['P1']==occupied['car']
    assert snap['sensors']['IR_P1']==1
    seq=snap['seq']
    duplicate=c.observe_sensor('IR_P1',True)
    assert duplicate['unchanged'] and c.snapshot()['seq']==seq
    cleared=c.observe_sensor('IR_P1',False)
    assert cleared['action']=='sensor_presence'
    assert c.snapshot()['slots']['P1'] is None
    assert c.snapshot()['cars'][occupied['car']]['status']=='SENSOR_CLEARED'


def test_slot_switch_consumes_entry_reservation_and_gate_inputs_are_guarded():
    c=ParkingController()
    car=act(c,'arrive')['car']
    act(c,'cross_entry')
    act(c,'clear_entry')
    result=c.observe_sensor('IR_P2',True)
    assert result['car']==car
    assert c.snapshot()['pending']==[]
    assert c.snapshot()['slots']['P2']==car

    c.observe_sensor('IN_A',True)
    previous=c.state
    with pytest.raises(DomainError):
        c.observe_sensor('IN_B',True)
    assert c.state==previous
    c.observe_sensor('IN_A',False)
    c.observe_sensor('IN_B',True)
    assert c.snapshot()['sensors']['IN_B']==1


def test_faulted_hardware_input_cannot_change_reported_state():
    c=ParkingController()
    act(c,'sensor_fault',sensor='IR_P3')
    previous=c.state
    with pytest.raises(DomainError):
        c.observe_sensor('IR_P3',True)
    assert c.state==previous
