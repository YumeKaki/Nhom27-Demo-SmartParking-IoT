"""Best-effort, one-way Telegram notifications; never runs on ingestion threads."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.request
from collections import deque


SENSORS = ("P1", "P2", "P3", "P4", "P5", "P6", "IN_A", "IN_B", "OUT_A", "OUT_B")


class TelegramNotifier:
    def __init__(self, token=None, chat_id=None, *, sender=None, retries=2):
        self.token = str(token if token is not None else os.getenv("TELEGRAM_BOT_TOKEN", ""))
        self.chat_id = str(chat_id if chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", ""))
        self.sender = sender or self._send_http
        self.retries = max(0, min(int(retries), 2))
        self.configured = bool(self.token.strip() and self.chat_id.strip())
        self._queue = queue.Queue(maxsize=64)
        self._seen = set()
        self._seen_order = deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.last_result = "NOT_CONFIGURED" if not self.configured else "NOT_SENT"
        self._online = False
        self._faults = set()

    def start(self, initial_snapshot=None):
        if initial_snapshot:
            self._faults = set(initial_snapshot.get("sensor_faults") or ())
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="telegram-notifier", daemon=True)
            self._thread.start()

    def status(self):
        return {"configured": self.configured,
                "service_ready": bool(self._thread and self._thread.is_alive()),
                "last_notification_result": self.last_result}

    def _send_http(self, message):
        body = json.dumps({"chat_id": self.chat_id, "text": message}).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/sendMessage", data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=4) as response:
                result = json.loads(response.read(4096))
                if response.status != 200 or not result.get("ok"):
                    raise RuntimeError("Telegram rejected notification")
        except urllib.error.HTTPError as exc:
            exc.close()
            raise RuntimeError(f"Telegram HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # urllib exceptions can contain the request URL, which embeds the bot token.
            raise RuntimeError("Telegram network request failed") from None

    def enqueue(self, identity, message):
        if not self.configured:
            self.last_result = "NOT_CONFIGURED"
            return False
        key = str(identity)
        with self._lock:
            if key in self._seen:
                return False
            self._seen.add(key)
            self._seen_order.append(key)
            while len(self._seen_order) > 512:
                self._seen.discard(self._seen_order.popleft())
        try:
            self._queue.put_nowait((key, message))
            self.last_result = "QUEUED"
            return True
        except queue.Full:
            self.last_result = "DROPPED_QUEUE_FULL"
            logging.warning("Telegram notification queue full; notification dropped")
            return False

    def observe_state(self, state):
        online = bool(state.get("transport", {}).get("device_online"))
        if online != self._online:
            self._online = online
            label = "ONLINE" if online else "OFFLINE"
            self.enqueue(f"device:{label}:{state.get('transport', {}).get('stream_id', 'backend')}",
                         f"Smart Parking: thiết bị {label}.")

    def on_commit(self, session, snapshot, event):
        """Called only after the authoritative SQLite save succeeds."""
        identity = f"{session}:{snapshot['run_id']}:{snapshot['seq']}"
        faults = set(snapshot.get("sensor_faults") or ())
        for name in sorted(faults - self._faults):
            self.enqueue(f"{identity}:fault:{name}", f"Smart Parking: cảm biến {name} báo lỗi.")
        for name in sorted(self._faults - faults):
            self.enqueue(f"{identity}:restore:{name}", f"Smart Parking: cảm biến {name} đã khôi phục.")
        self._faults = faults
        if event.get("action") == "arrive" and event.get("accepted") is True:
            car = event.get("car", "xe")
            self.enqueue(f"{identity}:reservation:{event.get('command_id', '')}",
                         f"Smart Parking: đã chấp nhận xe {car} vào bãi; run {snapshot['run_id']} seq {snapshot['seq']}.")

    def _run(self):
        while not self._stop.is_set():
            try:
                key, message = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            sent = False
            for attempt in range(self.retries + 1):
                try:
                    self.sender(message)
                    sent = True
                    break
                except Exception as exc:
                    if attempt < self.retries:
                        self._stop.wait(0.2 * (attempt + 1))
                    else:
                        logging.warning("Telegram notification failed (%s)", type(exc).__name__)
            self.last_result = "SENT" if sent else "FAILED"
            self._queue.task_done()

    def close(self, timeout=1.0):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
