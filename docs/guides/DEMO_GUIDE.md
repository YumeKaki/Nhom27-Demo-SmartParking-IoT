# Kịch bản demo Smart Parking IoT

Hướng dẫn này dùng firmware ESP32 trên Wokwi, broker public-test TLS và backend FastAPI hiện có. Public broker là dịch vụ công cộng; chỉ gửi dữ liệu mô phỏng, không gửi thông tin riêng.

## 1. Cài đặt và build

Trên Windows, cài Python 3.10 trở lên, VS Code cùng extension Wokwi, và PlatformIO CLI. Tại thư mục dự án chạy:

```powershell
python -m pip install -r requirements-mqtt.txt
python -m pip install platformio
python -m platformio run -d firmware/wokwi_mqtt -e esp32dev-public-test
```

`wokwi.toml` chọn binary public-test vừa build. Không chạy Python Device Simulator song song với Wokwi cùng device ID.

## 2. Khởi động hệ thống

1. Chạy `START_DEMO.bat`; launcher tự khởi động profile public-test. Launcher khởi động backend, mở Dashboard và workspace Wokwi.
2. Dùng `CHECK_DEMO.bat` để kiểm tra Backend Ready, Broker Connected, Device Online và Telemetry Fresh riêng biệt. Chỉ tiếp tục khi backend/broker sẵn sàng.
3. Trong VS Code nhấn **F1 → Wokwi: Start Simulator**. Đây là thao tác cần thực hiện trong Wokwi; launcher không tự bấm Start Simulator.
4. Chờ Serial báo Wi-Fi/MQTT connected, command subscription và telemetry. Truy cập URL được launcher in ra (mặc định `http://127.0.0.1:8000`, có thể chọn 8001 nếu 8000 không khả dụng); Dashboard 3D ở `/`, tổng quan 2D ở `/overview`.

Profile public-test dùng `test.mosquitto.org:8883`, TLS với CA `integrations/mosquitto.org.crt`, xác minh chứng chỉ bật, không xác thực user/password và namespace riêng theo cấu hình firmware. Không tắt kiểm tra TLS.

## 3. Kịch bản xe vào và đỗ

1. Trên Dashboard chọn ô trống và gửi lệnh **Xe đến**. Lệnh chỉ hoàn tất khi backend nhận ACK/report có `command_id` tương ứng.
2. Wokwi gửi state cảm biến cổng. Đặt IN_A gần vật cản (khoảng 20 cm), sau đó IN_A xa (khoảng 150 cm) và IN_B gần để mô phỏng xe đi qua từng vùng. Chờ telemetry giữa mỗi lần đổi khoảng cách.
3. Đặt IN_B xa để clear vùng cổng. Đặt HC-SR04 của ô đích gần (khoảng 20 cm) để báo occupied. Đối chiếu P1–P6 trên Dashboard 2D/3D.
4. Để xe rời bãi, dùng đúng ô đang occupied và làm theo guard/trạng thái hiển thị trên Dashboard; mô phỏng OUT_A rồi OUT_B bằng cách đổi khoảng cách cảm biến tương ứng. Không ép state từ UI.

Khoảng cách chính xác có thể dao động do mô phỏng/lọc; dùng gần để occupied và xa để free theo ngưỡng firmware. Thay đổi từng cảm biến, chờ bản tin mới rồi mới đổi cảm biến kế tiếp để dễ quan sát.

## 4. Đối chiếu và dừng

- Dashboard lấy state backend; FastAPI kiểm tra schema, session, `run_id` và `seq` trước khi commit SQLite rồi phát REST/WebSocket update.
- `CHECK_DEMO.bat` hiển thị riêng trạng thái backend, broker, thiết bị và độ mới telemetry. API health đơn thuần không chứng minh thiết bị online.
- `STOP_DEMO.bat` dừng backend do launcher quản lý. Dừng Wokwi riêng trong VS Code khi kết thúc.

## 5. Giao thức, kiểm thử và giới hạn

Xem [MQTT V2 contract](../protocols/MQTT_CONTRACT.md) để biết topic, payload và session/sequence rules.

Chạy `python -m pytest -q tests`, `node --test tests/*.test.mjs`, và lệnh PlatformIO ở trên để chạy test/build cục bộ. Kết quả test không thay thế nghiệm thu live; Wokwi là mô phỏng, chưa chứng minh phần cứng/barie vật lý.

Node-RED là nhánh giám sát tùy chọn, cần runtime/cấu hình riêng; Telegram cần token và chat ID trong environment runtime. Không có sẵn thông tin xác thực trong repository, vì vậy không mặc định các tích hợp này đang hoạt động.
