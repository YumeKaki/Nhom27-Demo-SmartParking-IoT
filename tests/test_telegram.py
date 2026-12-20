from integrations.telegram.telegram_monitor import Alerts


def sample(online=True, broker=True, available=1, faults=()):
    return dict(transport=dict(kind="MQTT_DEVICE",external_mqtt_connected=broker,
                               device_online=online,stale=not (broker and online)),
                reported=dict(counts=dict(available=available,capacity=3,occupied=2,reserved=1-available),
                              run_id="demo",seq=7,sensor_faults=list(faults)))


def test_alert_edges_restart_status_and_cooldown(tmp_path):
    path = tmp_path/"worker.db"
    a = Alerts(path)
    a.observe(sample(),1)
    a.observe(sample(available=0,faults=["IN_A"]),2)
    a.observe(sample(False),3)
    a.observe(sample(False,False),4)
    a.db.close()
    a = Alerts(path)
    a.observe(sample(available=0,faults=["IN_A"]),5)
    a.observe(sample(available=0,faults=["IN_A"]),6)
    a.requests([dict(update_id=4,message=dict(chat=dict(id=3),text="/status")),
                dict(update_id=5,message=dict(chat=dict(id=2),text="/status"))],"2",6,"Fresh")
    a.requests([dict(update_id=5,message=dict(chat=dict(id=2),text="/status"))],"2",7,"Fresh")
    a.observe(sample(),8)
    a.observe(sample(available=0),9)
    assert [r[0] for r in a.db.execute("select kind from pending order by id")] == [
        "full","fault:IN_A","offline","reconnect","recovered","status"]
    sent = []
    for _ in range(6):
        a.deliver(sent.append,10)
    assert len(sent)==6 and "seq 7" in sent[-1]
    a.db.close()


def test_delivery_retries_bounded():
    a = Alerts(":memory:")
    a.observe(sample(available=0),0)
    attempts = []
    def fail(msg):
        attempts.append(msg)
        raise OSError("test")
    for t in (0,1,5,6,15,19,100):
        a.deliver(fail,t)
    assert len(attempts)==3
    assert not a.db.execute("select * from pending").fetchall()
    a.db.close()

def test_recovered_waits_for_verified_snapshot_without_losing_edge():
    a=Alerts(':memory:');a.observe(sample(),0);a.observe(sample(False),1)
    state=sample();state['transport']['stale']=True;a.observe(state,2)
    assert [r[0] for r in a.db.execute('SELECT kind FROM pending')]==['offline']
    a.observe(sample(),3);a.observe(sample(),4)
    assert [r[0] for r in a.db.execute('SELECT kind FROM pending')]==['offline','recovered']
    a.db.close()
