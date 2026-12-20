# GROUP 27 – SMART PARKING IoT

Mô hình bãi đỗ xe thông minh dùng ESP32 trên Wokwi, mười cảm biến siêu âm HC-SR04 và Dashboard web 2D/3D. Backend tiếp nhận telemetry, lưu lịch sử SQLite và xác nhận lệnh thiết bị qua MQTT V2. Đây là mô phỏng học thuật, chưa điều khiển barie vật lý.

## Công nghệ

- **Firmware:** ESP32 Arduino, PlatformIO, HC-SR04, OLED, hai servo mô phỏng; `256dpi/MQTT@2.5.3`.
- **Giao tiếp thiết bị:** MQTT V2 qua TLS, QoS 1, session/run/sequence, heartbeat và command ACK/report.
- **Backend:** Python, FastAPI, Paho MQTT và SQLite.
- **Dashboard:** HTML, CSS, JavaScript thuần; Canvas 2D dùng để vẽ cảnh bãi đỗ 3D dạng phối cảnh. FastAPI phục vụ cả trang và API.
- **Kiểm thử:** pytest, Node.js built-in test runner và PlatformIO.

## Ảnh Dashboard

**Ảnh 3D:** `[CẦN ẢNH CHỤP THẬT CỦA DASHBOARD HIỆN TẠI]`<br>
**Ảnh 2D:** `[CẦN ẢNH CHỤP THẬT CỦA DASHBOARD HIỆN TẠI]`

Workspace có một preview 3 ô cũ và ảnh 6 ô từ phiên local simulator trước đây. Chúng không được dùng làm bằng chứng cho luồng Wokwi hiện tại. Cần chụp ảnh mới từ bản đang chạy trước khi thêm ảnh vào README.

## Chức năng chính

- Firmware đọc sáu ô P1–P6 và bốn vùng cổng IN_A/IN_B/OUT_A/OUT_B; lọc nhiễu, hysteresis, timeout và báo lỗi cảm biến.
- FastAPI kiểm tra schema, session, `run_id` và `seq`, lưu trạng thái/sự kiện/telemetry trong SQLite, rồi phát trạng thái đã xác minh qua WebSocket.
- Dashboard 3D hiển thị bãi xe và nhận command; trang 2D hiển thị tổng quan. Backend chỉ xác nhận command sau khi đối chiếu ACK/report với `command_id`.
- Firmware điều khiển OLED và servo trong Wokwi; cảm biến mô phỏng được thay đổi bằng thanh distance của Wokwi.
- Demo mặc định dùng public-test TLS broker. EMQX Cloud là profile riêng, cần deployment và credential bên ngoài.

## Kiến trúc và luồng dữ liệu

```text
ESP32 / Wokwi
  → MQTT V2 qua TLS, QoS 1
  → MQTT broker (public-test mặc định; EMQX Cloud là profile tùy chọn)
  → FastAPI / DeviceAdapter
  → SQLite
  → WebSocket (/ws)
  → Dashboard 3D (/) và tổng quan 2D (/overview)
```

Trong profile hiện tại, public-test broker là `test.mosquitto.org:8883` với CA xác minh trong `integrations/mosquitto.org.crt`. MQTT namespace là `smartparking/public-test/spiot3d-7e39c1/v2`. Broker công cộng không bảo đảm riêng tư; chỉ gửi dữ liệu demo. EMQX Cloud không phải broker mặc định của profile này.

## Cấu trúc repository

| Đường dẫn | Vai trò |
|---|---|
| `app.py` | Entry point FastAPI; phục vụ API, WebSocket và Dashboard. |
| `iot_core/` | MQTT adapter, contract, validation, nghiệp vụ, service và SQLite storage. Schema/khởi tạo DB nằm trong `iot_core/storage.py`. |
| `web/` | **Dashboard code**. `index.html` là entry point 3D; `overview.html` là entry point 2D; `app.js`, `scene3d.js` và `overview.js` xử lý UI/read model. |
| `firmware/wokwi_mqtt/` | Firmware Wokwi hiện tại, `diagram.json`, `wokwi.toml`, driver HC-SR04 và PlatformIO config. |
| `firmware/wokwi_serial/` | Firmware và cấu hình cho mode Wokwi Serial thay thế. |
| `firmware/connectivity/`, `firmware/http_probe/` | Probe kết nối/TLS; không phải firmware bãi xe chính. |
| `integrations/` | MQTT CA/flows và công cụ tích hợp tùy chọn, gồm Node-RED. |
| `tests/` | Python, JavaScript, MQTT contract, wiring và firmware filter tests. |
| `tools/` | Launcher/helper, observer và tiện ích project. |
| Root `.bat` files | Setup, start/check/stop demo và launcher cho các mode có sẵn. |
| `data/` | SQLite runtime; được tạo khi chạy và không đưa lên Git. |

Không tạo thư mục `backend/` hoặc `dashboard/` trùng với cấu trúc hiện tại: backend nằm ở `app.py`/`iot_core/`, còn Dashboard nằm ở `web/`.

## Cài đặt

Yêu cầu Windows, Python 3.10+, VS Code với Wokwi extension và PlatformIO CLI. Kết nối Internet cần thiết cho MQTT broker.

```powershell
python -m pip install -r requirements-mqtt.txt
python -m pip install platformio
python -m platformio run -d firmware/wokwi_mqtt -e esp32dev-public-test
```

`wokwi.toml` trỏ đến `.pio/build/esp32dev-public-test/firmware.bin` và `firmware.elf`. Đây là artifact được build tại máy, không commit vào repository. Không dùng `setInsecure()`; firmware public-test dùng CA đã tích hợp.

## Chạy Backend và Dashboard

Launcher khởi động backend, kiểm tra readiness và mở Dashboard trong trình duyệt:

1. Chạy `START_DEMO.bat`.
2. Chọn `public-test`.
3. Dashboard 3D: `http://127.0.0.1:8000/` (hoặc port launcher in ra nếu port mặc định không khả dụng).
4. Tổng quan 2D: thêm `/overview`.
5. Dùng `CHECK_DEMO.bat` để xem riêng backend, broker, thiết bị và telemetry; dùng `STOP_DEMO.bat` để dừng backend do launcher quản lý.

Dashboard không có frontend server/build riêng. FastAPI trả `web/index.html` ở `/`, `web/overview.html` ở `/overview` và static files qua `/web`. Hai trang lấy snapshot bằng `/api/state`, gửi command tới `/api/command` và nhận cập nhật qua WebSocket `/ws`.

## Firmware và Wokwi

Sau khi build thành công, mở `firmware/wokwi_mqtt/` trong VS Code, chọn **F1 → Wokwi: Start Simulator** rồi chờ Serial báo MQTT connected, command subscription và telemetry. Launcher mở đúng thư mục nhưng không tự bấm Start Simulator. Không chạy Python simulator cùng `ESP32-SIM-01`.

Cloud firmware là PlatformIO environment `esp32dev`; public-test là `esp32dev-public-test`. Public-test không cần MQTT username/password. Cloud cần cấu hình EMQX riêng và credential runtime; không lưu mật khẩu vào source hoặc repository. Xem [DEMO_GUIDE.md](DEMO_GUIDE.md) cho các bước đổi distance và demo command.

## Kết quả kiểm thử

Kết quả kiểm tra gần nhất: **Python 129 passed**, **JavaScript 16 passed**, và PlatformIO `esp32dev-public-test` build **PASS**. Build kiểm tra source nhưng không chứng minh Wokwi simulator đang chạy. Các test và build không thay thế nghiệm thu live E2E.

Evidence chọn lọc:

- [Public-test E2E](docs/dashboard-recovery-evidence/public-test-e2e-20261219-0218z.json): telemetry/API/SQLite/Dashboard và command ACK khớp trong phiên nghiệm thu. Evidence ghi rõ servo motion chưa được xác nhận độc lập và API timeout xảy ra sau khi chụp; [launcher recovery](docs/dashboard-recovery-evidence/launcher-recovery-20261219-0249z.json) ghi lần khôi phục sau đó.
- [Wokwi HC-SR04 observations](docs/wokwi-e2e-evidence/codex-ultrasonic-local-20261218.json) và [logic analyzer VCD](docs/wokwi-e2e-evidence/codex-ultrasonic-scope-20261218.vcd) ghi phép đo cảm biến/echo; đây không phải bằng chứng MQTT E2E.

## Giới hạn đã biết

- Wokwi là mô phỏng; chưa chứng minh ESP32 hoặc barie cơ khí ngoài thực tế.
- Public broker là môi trường dùng chung, không gửi dữ liệu riêng.
- Node-RED là nhánh giám sát tùy chọn; kết nối telemetry live hiện chưa được xác nhận. Telegram notifier cũng tùy chọn và cần credential runtime; chưa có evidence gửi live.
- Firmware QoS 1 retry chưa có fault-injection evidence xác nhận cùng packet ID và `DUP=1` khi mất PUBACK.
- Cần ảnh chụp mới từ Dashboard hiện tại trước khi trình bày ảnh như bằng chứng Wokwi.

## Tài liệu giao thức và demo

- [DEMO_GUIDE.md](DEMO_GUIDE.md)
- [MQTT_CONTRACT.md](MQTT_CONTRACT.md)
