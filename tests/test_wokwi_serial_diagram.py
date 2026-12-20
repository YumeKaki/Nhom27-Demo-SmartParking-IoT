import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _diagram():
    return json.loads(
        (ROOT / "firmware" / "wokwi_serial" / "diagram.physical.json").read_text(
            encoding="utf-8"
        )
    )


def _connected_pin(connections, component_id, pin):
    endpoint = f"{component_id}:{pin}"
    matches = [
        wire[1] if wire[0] == endpoint else wire[0]
        for wire in connections
        if endpoint in wire[:2]
    ]
    assert len(matches) == 1, f"{endpoint} must have exactly one connection"
    return matches[0]


def test_wokwi_diagram_preserves_unique_active_high_sensor_wiring():
    diagram = _diagram()
    parts = {part["id"]: part for part in diagram["parts"]}
    assert len(parts) == len(diagram["parts"])

    expected_gpio = {
        "p1": "D13",
        "p2": "D14",
        "p3": "D18",
        "p4": "RX2",
        "p5": "TX2",
        "p6": "D27",
        "inA": "D19",
        "inB": "D23",
        "outA": "D32",
        "outB": "D33",
    }
    used_gpio = set()
    for component_id, gpio in expected_gpio.items():
        part = parts[component_id]
        assert part["type"] == "wokwi-slide-switch"
        assert "label" not in part.get("attrs", {})
        assert _connected_pin(diagram["connections"], component_id, "1") == "esp:GND.1"
        assert _connected_pin(diagram["connections"], component_id, "2") == f"esp:{gpio}"
        assert _connected_pin(diagram["connections"], component_id, "3") == "esp:3V3"
        assert gpio not in used_gpio
        used_gpio.add(gpio)


def test_wokwi_diagram_keeps_servo_oled_wiring_and_supported_text_labels():
    diagram = _diagram()
    parts = {part["id"]: part for part in diagram["parts"]}
    connections = diagram["connections"]

    for component_id, gpio in (("servoIn", "D25"), ("servoOut", "D26")):
        assert _connected_pin(connections, component_id, "PWM") == f"esp:{gpio}"
        assert _connected_pin(connections, component_id, "V+") == "esp:VIN"
        assert _connected_pin(connections, component_id, "GND") == "esp:GND.1"

    assert parts["oled"]["type"] == "board-ssd1306"
    assert parts["oled"]["attrs"]["i2cAddress"].lower() == "0x3c"
    for pin, target in (
        ("VCC", "esp:VIN"),
        ("GND", "esp:GND.1"),
        ("SDA", "esp:D21"),
        ("SCL", "esp:D22"),
    ):
        assert _connected_pin(connections, "oled", pin) == target

    text_parts = [part for part in diagram["parts"] if part["type"] == "wokwi-text"]
    assert text_parts
    assert all(
        set(part.get("attrs", {})) == {"text"}
        and isinstance(part["attrs"]["text"], str)
        for part in text_parts
    )


def test_wokwi_diagram_uses_requested_two_row_sensor_layout():
    parts = {part["id"]: part for part in _diagram()["parts"]}
    assert parts["p1"]["top"] == parts["p2"]["top"] == parts["p3"]["top"]
    assert parts["p4"]["top"] == parts["p5"]["top"] == parts["p6"]["top"]
    assert parts["p1"]["top"] < parts["p4"]["top"] < parts["esp"]["top"]
    assert parts["esp"]["left"] < parts["oled"]["left"]
    assert parts["esp"]["top"] < parts["inA"]["top"] < parts["servoIn"]["top"]
    assert parts["esp"]["top"] < parts["outA"]["top"] < parts["servoOut"]["top"]


def test_explicit_switch_boot_presets_match_five_occupied_and_all_gate_beams_clear():
    diagram = _diagram()
    parts = {part["id"]: part for part in diagram["parts"]}
    preset_occupied = {"p1", "p3", "p4", "p5", "p6"}
    for name in ("p1", "p2", "p3", "p4", "p5", "p6",
                 "inA", "inB", "outA", "outB"):
        assert parts[name]["attrs"]["value"] == ("1" if name in preset_occupied else "")
    assert parts["oled"]["attrs"]["i2cAddress"].lower() == "0x3c"
