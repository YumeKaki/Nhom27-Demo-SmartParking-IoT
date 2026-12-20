# ESP32 Wokwi MQTT firmware

This PlatformIO project is the Wokwi device owner for `ESP32-SIM-01`. It reads six parking-bay HC-SR04 sensors (P1–P6) and four gate-zone HC-SR04 sensors (IN_A, IN_B, OUT_A, OUT_B), drives the OLED and two simulated servos, and exchanges MQTT V2 messages with the backend.

## Build

From the repository root:

```powershell
python -m platformio run -d firmware/wokwi_mqtt -e esp32dev-public-test
```

The `esp32dev-public-test` environment selects the public-test profile at compile time. `wokwi.toml` references its `.bin` and `.elf` under `.pio/build/`; build artifacts are generated locally and are not committed. The current public-test source builds successfully with PlatformIO platform `espressif32@6.12.0`, Arduino framework and ESP32 Dev Module.

## Runtime

Public-test connects to `test.mosquitto.org:8883` using `mosquitto_test_ca.h`, with certificate verification and no username/password. Do not use `setInsecure()` or put broker credentials in source.

The sensor driver samples asynchronously with a bounded echo timeout, applies per-input presence hysteresis, and reports invalid readings as faults. MQTT uses the V2 contract, TLS, QoS 1, session/run/sequence IDs, heartbeat, command ACK/report correlation and retained status/telemetry as defined by `../../docs/protocols/MQTT_CONTRACT.md`. Do not run another simulator with the same device ID while this firmware is active.

In VS Code, open this folder and run **F1 → Wokwi: Start Simulator**. See the root [DEMO_GUIDE.md](../../docs/guides/DEMO_GUIDE.md) for the complete end-to-end scenario.
