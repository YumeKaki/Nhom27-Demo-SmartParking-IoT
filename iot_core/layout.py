"""Single local layout contract. Hardware GPIO remains a Wokwi design candidate."""
SCHEMA_VERSION = 3
LAYOUT_ID = "local-six-v1"
SLOTS = tuple(f"P{i}" for i in range(1, 7))
CAPACITY = len(SLOTS)
SLOT_SENSORS = {slot: f"IR_{slot}" for slot in SLOTS}
GATE_SENSORS = ("IN_A", "IN_B", "OUT_A", "OUT_B")
SENSORS = (*SLOT_SENSORS.values(), *GATE_SENSORS)
def metadata():
    return dict(schema_version=SCHEMA_VERSION, layout_id=LAYOUT_ID,
                slots=list(SLOTS), sensors=list(SENSORS), capacity=CAPACITY)
