import json
from pathlib import Path


def test_candidate_pins_are_distinct_and_usable_for_m1_wiring():
    layout = json.loads((Path(__file__).resolve().parents[1]/"firmware/six_slot_layout.json").read_text())
    assert list(layout["slots"]) == ["P1","P2","P3","P4","P5","P6"]
    inputs = [*layout["slots"].values(),*layout["gates"].values()]
    pins = inputs + list(layout["servos"].values()) + [layout["i2c"][k] for k in ("sda","scl")]
    assert len(pins)==len(set(pins))==14
    # ESP32 DevKit v1 WROOM. Exclude flash, UART0, strapping and input-only pins for pull-ups.
    assert set(pins) <= {4,13,14,16,17,18,19,21,22,23,25,26,27,32,33}
