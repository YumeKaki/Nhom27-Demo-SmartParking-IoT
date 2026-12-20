# MQTT V2 contract — public-test demo

Broker `test.mosquitto.org:8883`, TLS certificate verification enabled, anonymous auth. Public broker is shared; use demo data only.

Device: `ESP32-SIM-01`

- Command: `smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/command`
- ACK: `smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/ack`
- Telemetry: `smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/telemetry`
- Heartbeat: `smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/heartbeat`
- Status: `smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/status`

- Command từ backend dùng `command_id`, `session`, `run_id`, `seq`, `expires`, `action` và `slot`/`sensor` tùy lệnh. Backend publish QoS 1 và không retain.
- Firmware publish heartbeat với `session` và `at`; telemetry chứa `session`, `snapshot` và `result`. ID của lệnh xuất hiện trong cả `result.command_id` và ACK. Một từ chối nghiệp vụ như `PARKING_FULL` có `result.accepted=false` và ACK `executed` nếu firmware đã xử lý và ghi nhận kết quả.
- Firmware Wokwi ghim `256dpi/MQTT@2.5.3`: QoS 1 cho telemetry, heartbeat, ACK/report/status và LWT; subscribe command QoS 1. Bản 2.5.3 kiểm packet ID PUBACK/SUBACK. Firmware giữ một publish thất bại trong RAM, thử lại cùng packet ID với DUP sau reconnect; consumer deduplicate theo run_id/seq và command_id. Chưa fault-inject để xác nhận DUP trên dây; pending không bền qua reboot mất điện. Python device cũng dùng QoS 1. Status và telemetry được retain. Backend và device dùng client ID riêng.
- Backend dùng heartbeat của session hiện hành, kiểm schema và version, rồi commit SQLite trước khi phát state lên WebSocket. Run mới sau reboot có thể bắt đầu lại từ seq 0. Lệnh reset trong cùng session phải khớp `command_id` đang chờ và tăng seq đúng một bước.
- Chỉ chạy một owner cho `ESP32-SIM-01`. Khi mất heartbeat hoặc chưa nhận telemetry của session mới, API báo `stale=true` và giữ snapshot cuối đã xác minh.
- Backend ghi nhớ session đã kết thúc trong suốt vòng đời tiến trình. Heartbeat cũ của session đó bị từ chối. Report trùng version và trùng nội dung không tạo event hoặc hàng telemetry thứ hai.
