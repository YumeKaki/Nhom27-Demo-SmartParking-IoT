"""Optional live UI regression: python tests/browser_smoke.py (Playwright + Edge)."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright, expect


sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from iot_core.layout import SENSORS, CAPACITY

def run(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        a, b = context.new_page(), context.new_page()
        errors = []
        for page in (a, b):
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.add_init_script("""window.WebSocket=class extends WebSocket {
                constructor(...args){super(...args);window.demoSocket=this}
            }""")
            page.goto(url)
            expect(page.locator("#sensorGrid .sensor")).to_have_count(len(SENSORS))
        # Hold only A's initial REST response; WS and commands use real server.
        a.add_init_script("""const original=window.fetch;
          window.fetch=async (...args)=>{const r=await original(...args);
          if(args[0]==='/api/state' && !window.release)
             await new Promise(resolve=>window.release=resolve);return r}""")
        a.reload()
        a.wait_for_function(f"window.release && document.querySelectorAll('.sensor').length==={len(SENSORS)}")
        command_requests=[]
        b.on("request", lambda request: command_requests.append(request) if request.url.endswith("/api/command") else None)
        b.locator("#arrive").dblclick()
        expect(a.locator("#entryVehicle")).to_have_text("CAR-001")
        assert len(command_requests)==1, "rapid double-click must produce one in-flight command"
        a.evaluate("window.release()")
        a.wait_for_timeout(150)
        expect(a.locator("#entryVehicle")).to_have_text("CAR-001", timeout=500)
        expect(a.locator("#eventLog")).to_contain_text("CAR-001", timeout=1500)
        for button in ("crossEntry", "clearEntry"):
            b.locator("#"+button).click()
        b.locator('[data-slot="P1"]').click()
        expect(a.locator("#metricOccupied")).to_contain_text("1")
        a.locator("#zoomIn").click()
        a.locator("#cameraReset").click()
        a.evaluate("window.demoSocket.close()")
        b.locator('[data-slot="P1"]').click()
        expect(a.locator("#exitVehicle")).to_have_text("CAR-001", timeout=5500)
        assert a.evaluate("window.demoSocket.readyState") == 1
        b.locator("#networkToggle").click()
        expect(a.locator("#dataQuality")).to_have_text("STALE")
        b.locator("#networkToggle").click()
        expect(a.locator("#dataQuality")).to_have_text("FRESH")
        b.locator("#faultSensor").select_option("IN_A")
        b.locator("#faultToggle").click()
        expect(a.locator("#sensorGrid .sensor.error")).to_have_count(1)
        expect(a.locator("#metricAvailable")).to_contain_text("0")
        expect(a.locator("#capacityText")).to_contain_text(str(CAPACITY))
        b.locator("#faultToggle").click()
        expect(b.locator("#sensorGrid .sensor.error")).to_have_count(0)
        b.route("**/api/command", lambda route: route.fulfill(status=503,
                content_type="application/json", body='{"detail":"smoke-write-failure"}'))
        b.locator("#arrive").click()
        expect(b.locator("#toast")).to_contain_text("smoke-write-failure")
        expect(b.locator("#metricReserved")).to_contain_text("0")
        assert httpx.get(url+"/api/state").json()["physical"]["entry"]["state"] == "CLOSED"
        box = b.locator("#scene").bounding_box()
        x, y = box["x"]+box["width"]/2, box["y"]+box["height"]/2
        b.mouse.move(x,y)
        b.mouse.down()
        b.mouse.move(x+50,y+25)
        b.mouse.up()
        b.mouse.wheel(0, -120)
        assert not errors, errors
        print("PASS live Edge: cross-tab, delayed REST, timeline, park, WS reconnect, stale/recovery, fault counts, rejected request, camera controls; pageerrors=0")
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, PARKING_MODE='legacy_bus', PARKING_DB=str(Path(tmp)/"ui.db"), PARKING_PORT=str(port),
                   MQTT_HOST="", PARKING_DEMO_TOKEN="")
        server = subprocess.Popen([sys.executable, "app.py"], env=env,
                                  cwd=Path(__file__).resolve().parents[1])
        try:
            for _ in range(40):
                try:
                    if httpx.get(url+"/api/state").is_success:
                        break
                except httpx.ConnectError:
                    time.sleep(.1)
            run(url)
        finally:
            server.terminate()
            server.wait(10)
