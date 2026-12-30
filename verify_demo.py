"""Pre-flight self-test for TECO DCIM MVP Live Protocol Demo."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from dcim_core import TECO_DCIM_Platform
from web_server import start_web_server


def post_json(path: str, body: dict, role: str = "operator"):
    req = urllib.request.Request(
        "http://127.0.0.1:8080" + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Role": role},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def get_overview():
    return json.loads(urllib.request.urlopen("http://127.0.0.1:8080/api/overview", timeout=3).read().decode("utf-8"))


def main():
    p = TECO_DCIM_Platform(print_terminal_logs=False)
    p.start()
    srv = start_web_server(p, port=8080)
    time.sleep(2.5)

    try:
        # 1. CLI raw protocol inspector
        out = subprocess.check_output(
            [sys.executable, "inspect_raw_protocols.py"],
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert "MODBUS TCP" in out and "BACnet/IP" in out and "SNMPv2c" in out and "CANONICAL DATA MODEL" in out
        print("[PASS] 1. inspect_raw_protocols.py live socket query succeeded")

        # 2. Web UI & Overview API
        html = urllib.request.urlopen("http://127.0.0.1:8080/", timeout=3).read().decode("utf-8")
        assert "TECO" in html
        ov = get_overview()
        protos = {pt["protocol"] for pt in ov["points"]}
        assert {"Modbus TCP", "BACnet/IP", "SNMPv2c"}.issubset(protos), f"Missing protocols: {protos}"
        print(f"[PASS] 2. /api/overview returned {len(ov['points'])} canonical points across {sorted(protos)}")

        # 3. Safe cooling command (Sent -> Accepted -> Completed)
        st, _ = post_json("/api/cooling/command", {"target_temp_c": 18.0}, "operator")
        assert st == 202, f"Expected 202, got {st}"
        time.sleep(3.0)
        ov = get_overview()
        assert ov["commands"][0]["status"] == "Completed", f"Expected Completed, got {ov['commands'][0]}"
        print(f"[PASS] 3. Safe cooling cmd (18.0C) Completed via MQTT -> actual={ov['commands'][0]['actual_temp_c']}C")

        # 4. Unsafe cooling command (< Dew Point -> Rejected)
        post_json("/api/cooling/command", {"target_temp_c": 10.0}, "operator")
        time.sleep(0.6)
        ov = get_overview()
        assert ov["commands"][0]["status"] == "Rejected", f"Expected Rejected, got {ov['commands'][0]}"
        print("[PASS] 4. Unsafe cooling cmd (10.0C) REJECTED by Container Controller safety interlock")

        # 5. Viewer RBAC Denied
        st, _ = post_json("/api/cooling/command", {"target_temp_c": 19.0}, "viewer")
        assert st == 403
        print("[PASS] 5. Viewer role cooling control DENIED by RBAC (403)")

        # 6. Power Write Red Line #1
        st, _ = post_json("/api/power/command", {"action": "trip"}, "operator")
        assert st == 403
        print("[PASS] 6. Power write BLOCKED by Red Line #1 (403)")

        # 7. SNMP Trap + Syslog + Offline Quality Degradation
        post_json("/api/demo/fault", {"action": "ups_trap"})
        post_json("/api/demo/fault", {"action": "toggle_pm2120_offline"})
        time.sleep(3.0)
        ov = get_overview()
        pm_q = [pt["quality"] for pt in ov["points"] if pt["device_id"] == "PM2120-01"][0]
        assert pm_q in ("Stale", "Comm Error"), f"Expected degraded quality, got {pm_q}"
        ev_protos = {e["protocol"] for e in ov["events"]}
        assert "SNMP Trap" in ev_protos and "Syslog RFC5424" in ev_protos
        print(f"[PASS] 7. SNMPv2-Trap + Syslog RFC5424 received & PM2120 quality degraded to '{pm_q}'")

        print("\nALL 7 END-TO-END DEMO CHECKS PASSED!")
    finally:
        srv.shutdown()
        p.stop()


if __name__ == "__main__":
    main()
