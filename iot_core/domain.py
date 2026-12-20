"""Deterministic *device-side* parking state machine.

No web framework, database, graphics or MQTT dependency belongs in this layer.
The state is a miniature simulation of the ESP32's decisions, NOT deployed firmware.
"""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from .layout import SLOTS, SENSORS, SCHEMA_VERSION, LAYOUT_ID
ACTIONS = ("arrive", "cross_entry", "clear_entry", "park", "leave", "cross_exit", "clear_exit", "sensor_fault", "sensor_restore", "network_off", "network_on", "reset")
DEVICE_EVENT_ACTIONS = ("sensor_presence", "gate_sensor")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class DomainError(ValueError):
    """Rejected command; original state MUST remain untouched."""


def initial_state(seq: int = 0) -> dict:
    return {
        "schema_version": SCHEMA_VERSION, "layout_id": LAYOUT_ID,
        "run_id": str(uuid4()), "seq": seq, "next_car": 1,
        "slots": {s: None for s in SLOTS}, "cars": {}, "pending": [],
        "entry": {"state": "CLOSED", "car": None, "A": False, "B": False},
        "exit": {"state": "CLOSED", "car": None, "A": False, "B": False},
        "sensor_faults": [], "network_online": True, "last_denied": None,
        "denied_count": 0, "entered": 0, "exited": 0,
    }


class ParkingController:
    def __init__(self, state: dict | None = None):
        self._state = deepcopy(state) if state else initial_state()
        self._assert_invariants(self._state)

    @property
    def state(self) -> dict:
        return deepcopy(self._state)

    @staticmethod
    def counts(st: dict) -> dict:
        occupied = sum(v is not None for v in st["slots"].values())
        reserved = len(st["pending"]) + int(st["entry"]["car"] is not None)
        raw = len(SLOTS) - occupied - reserved
        return {
            "capacity": len(SLOTS), "occupied": occupied,
            "physically_free": len(SLOTS) - occupied,
            "reserved": reserved, "available": raw,
            "admittable": 0 if st["sensor_faults"] else raw,
        }

    @staticmethod
    def _assert_invariants(st: dict) -> None:
        if sorted(st["slots"].keys()) != list(SLOTS):
            raise AssertionError("Layout mismatch: run tools/maintenance/migrate_six_slots.py on a COPY of legacy database")
        if st.get("schema_version") != SCHEMA_VERSION or st.get("layout_id") != LAYOUT_ID:
            raise AssertionError("Unsupported schema/layout; explicit database migration required")
        counts = ParkingController.counts(st)
        if counts["available"] < 0:
            raise AssertionError("OVERBOOKING: occupied + reserved > capacity")
        current = [v for v in st["slots"].values() if v]
        if len(current) != len(set(current)):
            raise AssertionError("Vehicle assigned to more than one slot")
        active = current + st["pending"] + [st[g]["car"] for g in ("entry", "exit") if st[g]["car"]]
        if len(active) != len(set(active)):
            raise AssertionError("Duplicate active reservation/occupancy")
        cars = st["cars"]
        if {cid for cid, car in cars.items() if car["status"] in ("ENTRY_PENDING", "ADMITTED", "PARKED", "EXITING")} != set(active):
            raise AssertionError("Unaccounted active vehicle")
        for slot, cid in st["slots"].items():
            if cid and (cid not in cars or cars[cid]["status"] != "PARKED" or cars[cid]["slot"] != slot):
                raise AssertionError("Parking slot and car records diverged")
        for cid in st["pending"]:
            if cid not in cars or cars[cid]["status"] != "ADMITTED":
                raise AssertionError("Reserved car has invalid state")
        for gate, expected_status in (("entry", "ENTRY_PENDING"), ("exit", "EXITING")):
            item = st[gate]
            if item["car"] and (item["car"] not in cars or cars[item["car"]]["status"] != expected_status):
                raise AssertionError("Gate car and state diverged")
            if (item["state"] == "CLOSED") != (item["car"] is None):
                raise AssertionError("Barrier and gate occupancy diverged")
            if item["A"] and item["B"]:
                raise AssertionError("Demo simplifies gate sensors to one active at a time")
        if not set(st["sensor_faults"]).issubset(SENSORS):
            raise AssertionError("Invalid sensor ID")

    @staticmethod
    def _need(condition: bool, message: str) -> None:
        if not condition:
            raise DomainError(message)

    def snapshot(self) -> dict:
        st = self._state
        sensors = {f"IR_{slot}": int(cid is not None) for slot, cid in st["slots"].items()}
        for gate_name, prefix in (("entry", "IN"), ("exit", "OUT")):
            sensors[f"{prefix}_A"] = int(st[gate_name]["A"])
            sensors[f"{prefix}_B"] = int(st[gate_name]["B"])
        for fault in st["sensor_faults"]:
            sensors[fault] = None
        return {
            "schema_version": SCHEMA_VERSION, "layout_id": LAYOUT_ID,
            "device_id": "ESP32-SIM-01", "run_id": st["run_id"], "seq": st["seq"],
            "generated_at": now(), "mode": "3D_SIMULATED_DEVICE",
            "slots": deepcopy(st["slots"]), "sensors": sensors,
            "entry": deepcopy(st["entry"]), "exit": deepcopy(st["exit"]),
            "counts": self.counts(st), "pending": st["pending"][:],
            "cars": deepcopy(st["cars"]), "network_online": st["network_online"],
            "sensor_faults": st["sensor_faults"][:], "entered": st["entered"],
            "exited": st["exited"], "denied_count": st["denied_count"],
            "last_denied": st["last_denied"],
        }

    def execute(self, action: str, *, slot: str | None = None, sensor: str | None = None) -> dict:
        self._need(action in ACTIONS, f"Lệnh không hỗ trợ: {action}")
        st = deepcopy(self._state)  # transactional: all rejection paths preserve prior state
        result: dict = {"action": action, "accepted": True}
        if action == "reset":
            st = initial_state(st["seq"])
            result["description"] = "Khởi tạo phiên mô phỏng mới"
        elif action == "arrive":
            self._need(st["entry"]["car"] is None, "Cổng vào đang có xe chờ qua")
            cid = f"CAR-{st['next_car']:03d}"
            st["next_car"] += 1
            if st["sensor_faults"] or self.counts(st)["available"] <= 0:
                reason = "SENSOR_UNCERTAIN" if st["sensor_faults"] else "PARKING_FULL"
                st["cars"][cid] = {"status": "DENIED", "slot": None}
                st["denied_count"] += 1
                st["last_denied"] = {"car": cid, "reason": reason, "at": now()}
                result.update(accepted=False, car=cid, reason=reason,
                              description="Từ chối xe: cảm biến không tin cậy" if st["sensor_faults"] else "Từ chối xe: không còn sức chứa")
            else:
                st["cars"][cid] = {"status": "ENTRY_PENDING", "slot": None}
                st["entry"] = {"state": "OPEN", "car": cid, "A": True, "B": False}
                result.update(car=cid, description=f"{cid} tới IN_A, giữ một chỗ, mở barie vào")
        elif action == "cross_entry":
            gate = st["entry"]
            self._need(gate["car"] is not None and gate["A"], "Chưa có xe hợp lệ tại cảm biến IN_A")
            self._need(not set(("IN_A", "IN_B")) & set(st["sensor_faults"]), "Cảm biến cổng vào không tin cậy, giữ barie ở trạng thái mở")
            cid = gate["car"]
            gate.update(A=False, B=True)
            result.update(car=cid, description=f"{cid} qua barie, IN_B phát hiện xe; cổng chưa được đóng")
        elif action == "clear_entry":
            gate = st["entry"]
            self._need(gate["car"] is not None and gate["B"], "Chưa xác nhận xe đã vượt cảm biến IN_B")
            self._need({"IN_A", "IN_B"}.isdisjoint(st["sensor_faults"]), "Cảm biến cổng vào lỗi: giữ barie mở")
            cid = gate["car"]
            st["cars"][cid]["status"] = "ADMITTED"
            st["pending"].append(cid)
            st["entry"] = {"state": "CLOSED", "car": None, "A": False, "B": False}
            st["entered"] += 1
            result.update(car=cid, description=f"{cid} qua cổng, đóng barie sau khi vùng cổng clear")
        elif action == "park":
            self._need(slot in SLOTS, "Chọn ô: " + ", ".join(SLOTS))
            self._need(st["slots"][slot] is None, f"{slot} đã có xe")
            self._need(bool(st["pending"]), "Chưa có xe hợp lệ đang chờ đỗ")
            self._need(f"IR_{slot}" not in st["sensor_faults"], f"Cảm biến IR_{slot} đang lỗi")
            cid = st["pending"].pop(0)
            st["slots"][slot] = cid
            st["cars"][cid] = {"status": "PARKED", "slot": slot}
            result.update(car=cid, slot=slot, description=f"{cid} đỗ tại {slot}; cảm biến IR_{slot}=1")
        elif action == "leave":
            self._need(slot in SLOTS, "Chọn ô: " + ", ".join(SLOTS))
            cid = st["slots"][slot]
            self._need(cid is not None, f"{slot} chưa có xe")
            self._need(st["exit"]["car"] is None, "Cổng ra đang xử lý một xe khác")
            self._need(f"IR_{slot}" not in st["sensor_faults"], f"Không xác nhận được trạng thái IR_{slot}")
            self._need(not set(("OUT_A", "OUT_B")) & set(st["sensor_faults"]), "Cảm biến cổng ra không tin cậy")
            st["slots"][slot] = None
            st["cars"][cid] = {"status": "EXITING", "slot": None}
            st["exit"] = {"state": "OPEN", "car": cid, "A": True, "B": False}
            result.update(car=cid, slot=slot, description=f"{cid} rời {slot}, OUT_A=1, mở barie ra")
        elif action == "cross_exit":
            gate = st["exit"]
            self._need(gate["car"] is not None and gate["A"], "Chưa có xe tại OUT_A")
            self._need(not set(("OUT_A", "OUT_B")) & set(st["sensor_faults"]), "Cảm biến cổng ra không tin cậy")
            gate.update(A=False, B=True)
            result.update(car=gate["car"], description=f"{gate['car']} đang qua OUT_B; chưa đóng barie")
        elif action == "clear_exit":
            gate = st["exit"]
            self._need(gate["car"] is not None and gate["B"], "Chưa xác nhận OUT_B clear")
            self._need({"OUT_A", "OUT_B"}.isdisjoint(st["sensor_faults"]), "Cảm biến cổng ra lỗi: giữ barie mở")
            cid = gate["car"]
            st["cars"][cid]["status"] = "EXITED"
            st["exit"] = {"state": "CLOSED", "car": None, "A": False, "B": False}
            st["exited"] += 1
            result.update(car=cid, description=f"{cid} đã rời bãi, đóng barie ra")
        elif action == "sensor_fault":
            self._need(sensor in SENSORS, "Tên cảm biến không hợp lệ")
            self._need(sensor not in st["sensor_faults"], f"{sensor} đã ở trạng thái lỗi")
            st["sensor_faults"].append(sensor)
            result.update(sensor=sensor, description=f"Cảm biến {sensor} không rõ trạng thái, khóa nhận xe mới")
        elif action == "sensor_restore":
            self._need(sensor in SENSORS, "Tên cảm biến không hợp lệ")
            self._need(sensor in st["sensor_faults"], f"{sensor} không bị lỗi")
            st["sensor_faults"].remove(sensor)
            result.update(sensor=sensor, description=f"Khôi phục cảm biến {sensor}")
        elif action == "network_off":
            self._need(st["network_online"], "Đã ở trạng thái mất kết nối")
            st["network_online"] = False
            result["description"] = "Mất đường truyền: controller vẫn xử lý tại chỗ; dashboard bị stale"
        elif action == "network_on":
            self._need(not st["network_online"], "Đường truyền đang hoạt động")
            st["network_online"] = True
            result["description"] = "Kết nối phục hồi: đồng bộ lại snapshot mới nhất"
        st["seq"] += 1
        self._assert_invariants(st)
        self._state = st
        result["seq"] = st["seq"]
        return result

    def observe_sensor(self, sensor: str, active: bool) -> dict:
        self._need(sensor in SENSORS, "Tên cảm biến không hợp lệ")
        self._need(type(active) is bool, "Trạng thái cảm biến phải là boolean")
        st = deepcopy(self._state)
        self._need(sensor not in st["sensor_faults"], f"Cảm biến {sensor} đang lỗi")
        result = {"accepted": True, "sensor": sensor, "active": active}

        if sensor.startswith("IR_"):
            slot = sensor[3:]
            current = st["slots"][slot]
            if bool(current) == active:
                return {"action": "sensor_presence", "accepted": True, "sensor": sensor,
                        "active": active, "unchanged": True, "seq": st["seq"],
                        "description": f"{sensor} không đổi"}
            if active:
                self._need(self.counts(st)["available"] > 0, "Không thể ghi nhận xe: bãi đã đầy")
                if st["pending"]:
                    cid = st["pending"].pop(0)
                else:
                    cid = f"CAR-{st['next_car']:03d}"
                    st["next_car"] += 1
                st["slots"][slot] = cid
                st["cars"][cid] = {"status": "PARKED", "slot": slot}
                result["description"] = f"{sensor} phát hiện xe tại {slot}"
            else:
                cid = current
                st["slots"][slot] = None
                st["cars"][cid] = {"status": "SENSOR_CLEARED", "slot": None}
                result["description"] = f"{sensor} không còn phát hiện xe tại {slot}"
            result.update(action="sensor_presence", slot=slot, car=cid)
        else:
            if sensor.startswith("IN_"):
                gate, beam = "entry", sensor[-1]
            else:
                gate, beam = "exit", sensor[-1]
            other = "B" if beam == "A" else "A"
            if st[gate][beam] == active:
                return {"action": "gate_sensor", "accepted": True, "sensor": sensor,
                        "active": active, "unchanged": True, "seq": st["seq"],
                        "description": f"{sensor} không đổi"}
            self._need(not (active and st[gate][other]),
                       "Hai cảm biến cùng một cổng không thể đồng thời hoạt động")
            st[gate][beam] = active
            result.update(action="gate_sensor", gate=gate, beam=beam,
                          description=f"{sensor}={'1' if active else '0'}")

        st["seq"] += 1
        self._assert_invariants(st)
        self._state = st
        result["seq"] = st["seq"]
        return result
