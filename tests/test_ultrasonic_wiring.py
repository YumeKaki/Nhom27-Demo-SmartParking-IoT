import json
import re
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1] / "firmware" / "wokwi_mqtt"


def test_ultrasonic_diagram_matches_firmware_pin_map():
    diagram = json.loads((PROJECT / "diagram.json").read_text())
    parts = {part["id"]: part for part in diagram["parts"]}
    assert len(parts) == len(diagram["parts"])
    assert all(part["type"] != "wokwi-slide-switch" for part in parts.values())
    edges = {frozenset(connection[:2]) for connection in diagram["connections"]}
    header = (PROJECT / "UltrasonicSensors.h").read_text()
    echo_pins = [int(pin) for pin in re.search(r"EchoPins\[Count\] = \{([^}]+)\}", header)[1].split(",")]
    assert len(echo_pins) == len(set(echo_pins)) == 10
    assert not set(echo_pins).intersection({0, 2, 4, 5, 12, 15, 16, 17, 21, 22, 25, 26})
    assert frozenset(("trigger1:Q7S", "trigger2:DS")) in edges
    board_aliases = {"16": "RX2", "17": "TX2"}
    for name, register in (("Data", "trigger1:DS"), ("Clock", "trigger1:SHCP"), ("Latch", "trigger1:STCP")):
        pin = re.search(fr"Trigger{name} = (\d+);", header)[1]
        assert frozenset((f"esp:{board_aliases.get(pin, f'D{pin}')}", register)) in edges
    for i, sensor in enumerate(("p1", "p2", "p3", "p4", "p5", "p6", "inA", "inB", "outA", "outB")):
        assert parts[sensor]["type"] == "wokwi-hc-sr04"
        assert parts[sensor + "High"]["attrs"]["value"] == "2200"
        assert parts[sensor + "Low"]["attrs"]["value"] == "3300"
        circuit = [
            (f"trigger{1 + i // 8}:Q{i % 8}", f"{sensor}:TRIG"),
            (f"{sensor}:ECHO", f"{sensor}High:1"),
            (f"{sensor}High:2", f"{sensor}Low:1"),
            (f"{sensor}Low:1", f"esp:D{echo_pins[i]}"),
            (f"{sensor}Low:2", "esp:GND.1"),
            (f"{sensor}:VCC", "esp:VIN"),
            (f"{sensor}:GND", "esp:GND.1"),
        ]
        assert all(frozenset(edge) in edges for edge in circuit)
