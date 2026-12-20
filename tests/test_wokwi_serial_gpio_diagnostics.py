"""Source-contract tests; runtime Wokwi GPIO/servo still needs live verification."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "firmware/wokwi_serial/sketch.ino").read_text(encoding="utf-8")


def _action_block():
    return SOURCE.split('bool applyAction(', 1)[1].split('bool applyObservation(', 1)[0]


def test_pong_exposes_read_only_raw_and_debounced_gpio():
    section = SOURCE.split('if (kind == "ping")', 1)[1].split(
        'if (kind == "session_start")', 1
    )[0]
    assert 'response["gpio_raw"]' in section
    assert 'response["gpio_debounced"]' in section
    assert 'digitalRead(SENSOR_PINS[i]) == HIGH ? 1 : 0' in section
    assert 'sendFrame(response)' in section


def test_all_ten_switches_are_reconciled_without_fabricated_edges():
    update = SOURCE.split('void updateInputs() {', 1)[1].split('void setup()', 1)[0]
    assert 'stableInputs[i] = candidateInputs[i]' in update
    assert update.index('stableInputs[i] = candidateInputs[i]') < update.index(
        'commitObservation(i, level == 1)'
    )
    assert 'expectedSensorValue(stateDoc, SENSOR_NAMES[i]) == level' in update
    assert 'for (int level = 0; level <= 1; ++level)' in update
    assert 'for (int i = 0; i < SENSOR_COUNT; ++i)' in update
    assert 'nowMs - lastInputReconcileAt[i] < INPUT_RECONCILE_RETRY_MS' in update
    assert 'if (result < 0)' in update
    assert 'storageFault = true' in update


def test_wokwi_command_never_directly_writes_physical_sensor_state():
    action = _action_block()
    for forbidden in (
        'entry["A"] =', 'entry["B"] =', 'exitGate["A"] =',
        'exitGate["B"] =', 'st["slots"][slot] =',
    ):
        assert forbidden not in action, f"Command must not synthesize GPIO: {forbidden}"
    assert 'entry["passed"] = true' in action
    assert 'exitGate["passed"] = true' in action
    assert 'entry["A"].as<bool>() || !entry["B"].as<bool>()' in action
    assert 'exitGate["A"].as<bool>() || !exitGate["B"].as<bool>()' in action
    assert 'reason = "Wokwi mode: gạt switch' in action


def test_exit_follows_physical_slot_off_and_sensor_out_a():
    action = _action_block()
    observe = SOURCE.split('bool applyObservation(', 1)[1].split('String commandFingerprint(', 1)[0]
    assert 'st["departed"].as<JsonArray>()' in action
    assert 'departed.remove(static_cast<size_t>(departureIndex))' in action
    assert 'exitGate["A"].as<bool>()' in action
    assert 'st["cars"][cid]["status"] = "WAIT_EXIT"' in observe
    assert 'departure["slot"] = slot' in observe
    assert 'st["slots"][slot] = nullptr' in observe


def test_expiry_and_serial_safety_guards_preserved():
    for guard in (
        'COMMAND_EXPIRED_OR_CLOCK_UNAVAILABLE', 'STALE_SEQUENCE', 'STALE_SESSION',
        'NVS_PERSIST_FAILED', 'COMMAND_ID_CONFLICT', 'CLOCK_UNAVAILABLE',
    ):
        assert guard in SOURCE


def test_input_boot_baseline_debounced_before_any_nvs_reconciliation():
    setup = SOURCE.split('void setup() {', 1)[1].split('void loop()', 1)[0]
    input_sampler = SOURCE.split('void startInputSampling() {', 1)[1].split('void setup()', 1)[0]
    assert 'startInputSampling();' in setup
    assert 'stableInputs[i] = -1' in input_sampler
    assert 'if (!allStable) return' in input_sampler
    assert input_sampler.index('if (!allStable) return') < input_sampler.index(
        'commitObservation(i, level == 1)'
    )
    assert 'INPUT_DEBOUNCE_MS' in input_sampler
    assert 'syncInputsOnBoot();' not in setup


def test_pong_includes_input_and_oled_ready_health_without_changing_state():
    ping = SOURCE.split('if (kind == "ping")', 1)[1].split(
        'if (kind == "session_start")', 1
    )[0]
    for field in ('gpio_raw', 'gpio_debounced', 'input_baseline_ready',
                  'oled', 'ready', 'i2c_found', 'last_probe_ms', 'storage_fault'):
        assert f'"{field}"' in ping
    assert 'persistBundle' not in ping


def test_last_available_slot_consumes_existing_entry_reservation():
    observation = SOURCE.split('bool applyObservation(', 1)[1].split(
        'String commandFingerprint(', 1
    )[0]
    assert 'if (!pending.size() && availableCount(st) <= 0) return false;' in observation
    assert observation.index('pending.remove(0)') < observation.index(
        'st["slots"][slot] = cid'
    )


def test_oled_observes_gpio_and_snapshot_without_mutating_fsm():
    oled = (ROOT / 'firmware/wokwi_serial/DisplayController.h').read_text(
        encoding='utf-8'
    )
    assert 'void ensureReady(uint32_t nowMs)' in oled
    assert 'Wire.begin(SDA_PIN, SCL_PIN)' in oled
    assert 'I2C_ADDRESS = 0x3C' in oled
    for label in ('SW P:', 'FW P:', 'SW IN:', 'FW IN:', 'GATE I:', 'OCC:',
                  'SW/FW DIFF - CHECK', 'BOOT: INPUT SYNC', 'ERROR: NVS STORAGE'):
        assert label in oled
    for forbidden in ('persistBundle(', 'applyObservation(', 'entryServo.write(',
                      'exitServo.write('):
        assert forbidden not in oled
