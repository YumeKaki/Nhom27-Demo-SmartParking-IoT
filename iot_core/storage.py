"""SQLite historian for device snapshots, events, and durable simulation state."""
import os
import json
import sqlite3
import threading
from pathlib import Path
from .domain import now
from .layout import SCHEMA_VERSION, LAYOUT_ID


class Storage:
    def __init__(self, db_path: str, *, exclusive=False):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.lease = None
        self.lock = threading.RLock()
        if exclusive and str(db_path) != ':memory:':
            self.lease = open(str(db_path)+'.controller.lock','a+b')
            self.lease.seek(0,2)
            if self.lease.tell()==0:self.lease.write(b'1');self.lease.flush()
            self.lease.seek(0)
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(self.lease.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(self.lease.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:
                self.lease.close();self.lease=None
                raise RuntimeError('Another authoritative controller owns this database')
        self.con = sqlite3.connect(db_path, check_same_thread=False)
        try:
            exists=self.con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_state'").fetchone()
            row=self.con.execute('SELECT document FROM device_state WHERE id=1').fetchone() if exists else None
            if row:
                st=json.loads(row[0])
                if st.get('schema_version')!=SCHEMA_VERSION or st.get('layout_id')!=LAYOUT_ID:
                    raise ValueError('Legacy/incompatible DB: explicit copy migration required; original left unchanged')
        except Exception:
            self.close()
            raise
        self.con.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock, self.con:
            self.con.executescript("""
                CREATE TABLE IF NOT EXISTS device_state (id INTEGER PRIMARY KEY CHECK(id=1), document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, seq INTEGER NOT NULL, action TEXT NOT NULL, description TEXT NOT NULL, accepted INTEGER NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS telemetry (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, seq INTEGER NOT NULL, topic TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_telemetry_at ON telemetry(at);
            """)

    def load_state(self) -> dict | None:
        with self.lock:
            row = self.con.execute("SELECT document FROM device_state WHERE id=1").fetchone()
        return json.loads(row["document"]) if row else None

    def save(self, state: dict, event: dict, telemetry: tuple[str, dict] | None):
        with self.lock, self.con:
            self.con.execute("INSERT INTO device_state(id,document) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document", (json.dumps(state),))
            self.con.execute("INSERT INTO events(at,seq,action,description,accepted,detail) VALUES(?,?,?,?,?,?)",
                             (now(), event["seq"], event["action"], event["description"], int(event.get("accepted", True)), json.dumps(event)))
            if telemetry:
                topic, payload = telemetry
                self.con.execute("INSERT INTO telemetry(at,seq,topic,payload) VALUES(?,?,?,?)",
                                 (now(), payload["seq"], topic, json.dumps(payload)))

    def add_telemetry(self, topic: str, payload: dict):
        with self.lock, self.con:
            self.con.execute("INSERT INTO telemetry(at,seq,topic,payload) VALUES(?,?,?,?)", (now(), payload["seq"], topic, json.dumps(payload)))

    def events(self, limit: int = 100) -> list[dict]:
        with self.lock:
            rows = self.con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 500),)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]

    def telemetry(self, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.con.execute("SELECT * FROM telemetry ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 500),)).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def close(self):
        with self.lock:
            self.con.close()
            if self.lease:
                self.lease.close();self.lease=None
