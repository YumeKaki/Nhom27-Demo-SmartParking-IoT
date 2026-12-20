"""Optional loopback read-model consumer. Run one worker per bot/chat."""
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class Alerts:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT);
          CREATE TABLE IF NOT EXISTS pending (id INTEGER PRIMARY KEY, kind TEXT, body TEXT,
            attempts INTEGER DEFAULT 0, due INTEGER);
          CREATE TABLE IF NOT EXISTS cooldown (kind TEXT PRIMARY KEY, until INTEGER);
        """)

    def get(self, name):
        row = self.db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, name, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (name, json.dumps(value)))

    def enqueue(self, kind, text, now):
        hit = self.db.execute("SELECT until FROM cooldown WHERE kind=?", (kind,)).fetchone()
        if hit and now < hit[0]:
            return
        self.db.execute("INSERT OR REPLACE INTO cooldown VALUES(?,?)", (kind, now+60))
        self.db.execute("INSERT INTO pending(kind,body,due) VALUES(?,?,?)", (kind,text,now))

    def observe(self, state, now):
        t, s = state["transport"], state["reported"]
        if t["kind"] != "MQTT_DEVICE":
            return
        with self.db:
            prev = self.get("transport")
            broker, online = t["external_mqtt_connected"], t["device_online"]
            if prev and not prev[0] and broker:
                self.enqueue("reconnect","MQTT đã kết nối lại.",now)
            if prev and prev[1] and not online and broker:
                self.enqueue("offline","Thiết bị offline theo heartbeat/LWT của backend.",now)
            if prev and not prev[1] and online:
                self.put("awaiting_recovery",True)
            if online and not t["stale"] and self.get("awaiting_recovery"):
                self.enqueue("recovered","Thiết bị phục hồi; telemetry đã xác minh.",now)
                self.put("awaiting_recovery",False)
            self.put("transport",[broker,online])
            if not s or t["stale"]:
                return
            previous = self.get("alarm_state") or {}
            full = s["counts"]["available"] == 0
            faults = sorted(s["sensor_faults"])
            if full and not previous.get("full"):
                self.enqueue("full","Bãi đã hết sức chứa.",now)
            for fault in set(faults) - set(previous.get("faults", [])):
                self.enqueue("fault:" + fault,"Lỗi cảm biến " + fault,now)
            self.put("alarm_state",dict(full=full,faults=faults))
            self.put("summary",f'{s["counts"]["occupied"]}/{s["counts"]["capacity"]} đã đỗ, '
                     f'{s["counts"]["reserved"]} giữ chỗ · run {s["run_id"]} · seq {s["seq"]}')

    def requests(self, updates, chat, now, quality):
        with self.db:
            offset = self.get("offset") or 0
            for item in updates:
                if item["update_id"] < offset:
                    continue
                msg = item.get("message", {})
                if str(msg.get("chat",{}).get("id")) == chat and msg.get("text") == "/status":
                    text = self.get("summary") or "Chưa nhận telemetry."
                    self.enqueue("status",quality + " · " + text,now)
                offset = item["update_id"] + 1
            self.put("offset",offset)

    def deliver(self, send, now):
        row = self.db.execute("SELECT id,body,attempts FROM pending WHERE due<=? ORDER BY id LIMIT 1",(now,)).fetchone()
        if not row:
            return
        try:
            send(row[1])
        except (OSError,ValueError,RuntimeError):
            with self.db:
                if row[2] < 2:
                    self.db.execute("UPDATE pending SET attempts=attempts+1,due=? WHERE id=?", (now+5*(2**row[2]),row[0]))
                    return
                print("Telegram delivery exhausted after 3 attempts", file=sys.stderr)
        with self.db:
            self.db.execute("DELETE FROM pending WHERE id=?", (row[0],))


def main():
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to enable this worker")
    folder = Path(__file__).resolve().parent / "data"
    folder.mkdir(exist_ok=True)
    identity = hashlib.sha256((token.split(":")[0]+"|"+chat).encode()).hexdigest()[:16]
    alerts = Alerts(folder / ("alerts-" + identity + ".sqlite3"))
    def api(method, fields):
        req = Request("https://api.telegram.org/bot"+token+"/"+method, data=urlencode(fields).encode())
        with urlopen(req,timeout=5) as resp:
            reply = json.load(resp)
        if not reply.get("ok"):
            raise RuntimeError("Telegram API error")
        return reply["result"]
    base = "http://127.0.0.1:" + str(int(os.getenv("PARKING_PORT","8000")))
    try:
        while True:
            now = int(time.time())
            quality = "Không đọc được backend"
            try:
                with urlopen(base + "/api/state",timeout=3) as r:
                    state = json.load(r)
                alerts.observe(state,now)
                quality = "Telemetry cũ" if state["transport"]["stale"] else "Telemetry mới"
            except (OSError,ValueError,KeyError,TypeError):
                pass
            try:
                updates = api("getUpdates",dict(timeout=0,limit=20,offset=alerts.get("offset") or 0))
                alerts.requests(updates,chat,now,quality)
            except (OSError,ValueError,RuntimeError):
                pass
            alerts.deliver(lambda msg: api("sendMessage",dict(chat_id=chat,text=msg)),now)
            time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        alerts.db.close()


if __name__ == "__main__":
    main()
