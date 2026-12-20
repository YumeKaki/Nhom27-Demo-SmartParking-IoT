import time

from iot_core.telegram_notifier import TelegramNotifier


def wait_done(notifier):
    notifier._queue.join()


def test_missing_token_degrades_without_backend_failure(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    notifier = TelegramNotifier(token="", chat_id="test-chat")
    notifier.start()
    assert notifier.status() == {"configured": False, "service_ready": True,
                                  "last_notification_result": "NOT_CONFIGURED"}
    assert not notifier.enqueue("one", "message")
    notifier.close()


def test_invalid_chat_id_failure_does_not_crash_notifier():
    attempts = []
    def reject(_message):
        attempts.append(True)
        raise RuntimeError("chat not found")
    notifier = TelegramNotifier("token-for-test", "bad-chat", sender=reject)
    notifier.start()
    notifier.enqueue("x", "message")
    wait_done(notifier)
    assert len(attempts) == 3
    assert notifier.status()["configured"] is True
    assert notifier.status()["service_ready"] is True
    assert notifier.status()["last_notification_result"] == "FAILED"
    notifier.close()


def test_online_offline_only_emit_transitions():
    sent = []
    notifier = TelegramNotifier("test", "123", sender=sent.append)
    notifier.start()
    notifier.observe_state({"transport": {"device_online": False, "stream_id": "s"}})
    notifier.observe_state({"transport": {"device_online": True, "stream_id": "s"}})
    notifier.observe_state({"transport": {"device_online": True, "stream_id": "s"}})
    notifier.observe_state({"transport": {"device_online": False, "stream_id": "s"}})
    wait_done(notifier)
    assert sent == ["Smart Parking: thiết bị ONLINE.", "Smart Parking: thiết bị OFFLINE."]
    notifier.close()


def test_committed_sensor_fault_restore_and_duplicate_delivery_are_deduplicated():
    sent = []
    notifier = TelegramNotifier("test", "123", sender=sent.append)
    notifier.start({"sensor_faults": []})
    snapshot = {"run_id": "run-1", "seq": 4, "sensor_faults": ["P2"]}
    notifier.on_commit("session-1", snapshot, {"action": "sensor_fault"})
    notifier.on_commit("session-1", snapshot, {"action": "sensor_fault"})
    notifier.on_commit("session-1", {**snapshot, "seq": 5, "sensor_faults": []},
                        {"action": "sensor_restore"})
    wait_done(notifier)
    assert sent == ["Smart Parking: cảm biến P2 báo lỗi.", "Smart Parking: cảm biến P2 đã khôi phục."]
    notifier.close()


def test_reservation_notified_once_only_after_commit_callback():
    sent = []
    notifier = TelegramNotifier("test", "123", sender=sent.append)
    notifier.start()
    snap = {"run_id": "run-2", "seq": 8, "sensor_faults": []}
    event = {"action": "arrive", "accepted": True, "car": "CAR-007", "command_id": "cmd-7"}
    notifier.on_commit("session-2", snap, event)
    notifier.on_commit("session-2", snap, event)
    notifier.on_commit("session-2", {**snap, "seq": 9},
                        {"action": "arrive", "accepted": False, "car": "CAR-008"})
    wait_done(notifier)
    assert len(sent) == 1 and "CAR-007" in sent[0]
    notifier.close()


def test_timeout_retry_is_bounded_and_does_not_raise_to_caller():
    attempts = []
    def timeout(_message):
        attempts.append(time.monotonic())
        raise TimeoutError("synthetic test timeout")
    notifier = TelegramNotifier("test", "123", sender=timeout, retries=2)
    notifier.start()
    started = time.monotonic()
    assert notifier.enqueue("timeout", "message")
    wait_done(notifier)
    assert len(attempts) == 3
    assert time.monotonic() - started < 2
    assert notifier.last_result == "FAILED"
    notifier.close()


def test_queue_failure_does_not_block_producer():
    notifier = TelegramNotifier("test", "123", sender=lambda _message: None)
    notifier.start()
    started = time.monotonic()
    for n in range(500):
        notifier.enqueue(f"event-{n}", "message")
    assert time.monotonic() - started < 1
    wait_done(notifier)
    notifier.close()


def test_sender_exception_content_is_not_logged(caplog):
    secret = "dummy-token-must-not-leak"
    def fail(_message):
        raise RuntimeError(secret)
    notifier = TelegramNotifier("test", "123", sender=fail, retries=0)
    notifier.start()
    notifier.enqueue("redaction", "message")
    wait_done(notifier)
    notifier.close()
    assert secret not in caplog.text
