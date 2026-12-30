"""
TECO DCIM MVP Core Platform (WS1–WS4) for Live Protocol Demo:
- Multi-protocol Collector (Modbus TCP, BACnet/IP, SNMPv2c, MQTT 3.1.1, Syslog RFC 5424)
- Canonical Data Model (WS2) with Data Quality flags (Normal / Stale / Comm Error)
- Preliminary Anomaly Detection (WS2) separated from Native Device Alerts
- Cooling Command & Feedback State Machine (WS4) via MQTT Container Controller
- RBAC + Audit Log + Power Read-Only Enforcement (Red Line #1 & #2)
"""

import collections
import json
import threading
import time
from typing import Any, Deque, Dict, List, Optional

from protocols.bacnet_ip import (
    BACnetCDUServer,
    OBJ_ANALOG_INPUT,
    OBJ_ANALOG_VALUE,
    OBJ_BINARY_INPUT,
    read_bacnet_object,
)
from protocols.modbus_tcp import ModbusPowerMeterServer, read_holding_registers
from protocols.mqtt_broker import EmbeddedMQTTBroker, SimpleMQTTClient, VirtualContainerController
from protocols.snmp_v2c import (
    OID_BATTERY_CHARGE,
    OID_BATTERY_STATUS,
    OID_INPUT_VOLTAGE,
    OID_OUTPUT_LOAD,
    OID_TRAP_DETAIL,
    SNMPTrapReceiver,
    SNMPUPSAgent,
    snmp_get,
)
from protocols.syslog_rfc5424 import SyslogReceiver, send_syslog

# ANSI Colors for live terminal protocol log
ANSI_COLORS = {
    "MODBUS": "\033[94m",   # Blue
    "BACNET": "\033[96m",   # Cyan
    "SNMP": "\033[93m",     # Yellow
    "MQTT": "\033[95m",     # Magenta
    "CTRL": "\033[92m",     # Green
    "SYSLOG": "\033[91m",   # Red
    "REST": "\033[97m",     # White
    "DCIM": "\033[36m",     # Teal
}
ANSI_RESET = "\033[0m"


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def local_hms() -> str:
    return time.strftime("%H:%M:%S", time.localtime())


class TECO_DCIM_Platform:
    def __init__(self, print_terminal_logs: bool = True):
        self.print_terminal_logs = print_terminal_logs
        self._lock = threading.Lock()
        self._stop = threading.Event()

        # Protocol logs ring buffer
        self.logs: Deque[Dict[str, str]] = collections.deque(maxlen=150)

        # Canonical Data Model store: point_id -> dict
        self.points: Dict[str, Dict[str, Any]] = {}
        # Latest raw protocol snapshots for Side-by-Side comparison
        self.raw_snapshots: Dict[str, Any] = {}
        # Time-series history (last 60 samples for charts)
        self.history: Deque[Dict[str, Any]] = collections.deque(maxlen=60)

        # Events / Alerts (Native Device Alert vs Platform Anomaly Event)
        self.events: Deque[Dict[str, Any]] = collections.deque(maxlen=100)
        self._active_anomalies: Dict[str, bool] = {}

        # Cooling Command State Machine (WS4)
        self.commands: List[Dict[str, Any]] = []
        self._cmd_seq = 0

        # Audit Log (RBAC)
        self.audit_log: Deque[Dict[str, Any]] = collections.deque(maxlen=100)

        # Simulators
        self.modbus_meter = ModbusPowerMeterServer(log_cb=self.log)
        self.bacnet_cdu = BACnetCDUServer(log_cb=self.log)
        self.snmp_ups = SNMPUPSAgent(log_cb=self.log)
        self.snmp_trap_rx = SNMPTrapReceiver(on_trap=self._on_snmp_trap, log_cb=self.log)
        self.syslog_rx = SyslogReceiver(on_message=self._on_syslog, log_cb=self.log)
        self.mqtt_broker = EmbeddedMQTTBroker(log_cb=self.log)
        self.container_ctrl = VirtualContainerController(
            cdu_server=self.bacnet_cdu,
            syslog_sender=lambda sev, app, msg: send_syslog(sev, app, msg),
            log_cb=self.log,
        )
        self.dcim_mqtt = SimpleMQTTClient("teco-dcim-core")
        self._poll_thread: Optional[threading.Thread] = None

    def log(self, proto: str, message: str):
        entry = {"time": local_hms(), "protocol": proto, "message": message}
        with self._lock:
            self.logs.appendleft(entry)
        if self.print_terminal_logs:
            c = ANSI_COLORS.get(proto, "")
            print(f"[{entry['time']}] {c}[{proto:<6}]{ANSI_RESET} {message}", flush=True)

    def _add_event(self, source_type: str, protocol: str, device: str, severity: str, message: str):
        ev = {
            "id": f"EVT-{int(time.time() * 1000) % 1000000:06d}",
            "time": utc_now(),
            "local_time": local_hms(),
            "source_type": source_type,  # "Native Device Alert" | "Platform Anomaly Event"
            "protocol": protocol,
            "device": device,
            "severity": severity,  # CRITICAL | WARNING | INFO
            "message": message,
        }
        with self._lock:
            self.events.appendleft(ev)

    def _add_audit(self, role: str, action: str, target: str, result: str, detail: str):
        rec = {
            "time": local_hms(),
            "timestamp": utc_now(),
            "role": role,
            "action": action,
            "target": target,
            "result": result,
            "detail": detail,
        }
        with self._lock:
            self.audit_log.appendleft(rec)

    def start(self):
        self.log("DCIM", "Starting TECO DCIM MVP Local Protocol Simulator & Core Platform...")
        self.modbus_meter.start()
        self.bacnet_cdu.start()
        self.snmp_ups.start()
        self.snmp_trap_rx.start()
        self.syslog_rx.start()
        self.mqtt_broker.start()
        time.sleep(0.2)

        self.container_ctrl.start()
        self.dcim_mqtt.connect()
        self.dcim_mqtt.subscribe(VirtualContainerController.TOPIC_ACK, self._on_mqtt_ack)
        self.dcim_mqtt.subscribe(VirtualContainerController.TOPIC_FEEDBACK, self._on_mqtt_feedback)
        self.log("MQTT", "DCIM Core subscribed to cooling/ack and cooling/feedback")

        # Initial Syslog startup event
        send_syslog(6, "teco-gateway-01", "OT Gateway online: Modbus TCP, BACnet/IP, SNMPv2c, MQTT active")

        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name="DCIM-Collector")
        self._poll_thread.start()

    def stop(self):
        self._stop.set()
        self.dcim_mqtt.close()
        self.container_ctrl.stop()
        self.mqtt_broker.stop()
        self.syslog_rx.stop()
        self.snmp_trap_rx.stop()
        self.snmp_ups.stop()
        self.bacnet_cdu.stop()
        self.modbus_meter.stop()

    # --- Asynchronous Event Handlers (SNMP Trap, Syslog, MQTT) ---

    def _on_snmp_trap(self, pkt: Dict[str, Any]):
        vbs = dict(pkt["varbinds"])
        detail = str(vbs.get(OID_TRAP_DETAIL, f"SNMPv2-Trap received: {vbs}"))
        self.log("SNMP", f"TRAP RECEIVED <- {detail}")
        self._add_event("Native Device Alert", "SNMP Trap", "UPS-01", "CRITICAL", detail)

    def _on_syslog(self, parsed: Dict[str, str]):
        self.log("SYSLOG", f"<{parsed['severity']}> {parsed['app']}: {parsed['message']}")
        sev = "CRITICAL" if parsed["severity_code"] <= 3 else ("WARNING" if parsed["severity_code"] == 4 else "INFO")
        self._add_event("Native Device Alert", "Syslog RFC5424", parsed["app"], sev, parsed["message"])

    def _on_mqtt_ack(self, topic: str, raw_msg: bytes):
        data = json.loads(raw_msg.decode("utf-8"))
        cmd_id = data["command_id"]
        status = data["status"]
        reason = data.get("reason", "")
        self.log("MQTT", f"RX {topic} | {cmd_id} -> {status}: {reason}")
        with self._lock:
            for c in self.commands:
                if c["command_id"] == cmd_id:
                    c["status"] = status
                    c["ack_time"] = local_hms()
                    c["reason"] = reason
                    break
        if status == "Rejected":
            self._add_event("Platform Anomaly Event", "MQTT Ctrl", "ContainerCtrl-01", "WARNING", f"{cmd_id}: {reason}")

    def _on_mqtt_feedback(self, topic: str, raw_msg: bytes):
        data = json.loads(raw_msg.decode("utf-8"))
        cmd_id = data["command_id"]
        actual = data.get("actual_supply_temp_c")
        self.log("MQTT", f"RX {topic} | {cmd_id} -> Completed (actual={actual}°C)")
        with self._lock:
            for c in self.commands:
                if c["command_id"] == cmd_id:
                    c["status"] = "Completed"
                    c["completed_time"] = local_hms()
                    c["actual_temp_c"] = actual
                    c["reason"] = data.get("reason", "")
                    break

    # --- Periodic Collector & Canonical Normalization (WS2) ---

    def _update_point(
        self,
        point_id: str,
        device_id: str,
        domain: str,
        protocol: str,
        raw_source: str,
        raw_value: Any,
        value: Any,
        unit: str,
        access: str = "RO",
    ):
        now_ep = time.time()
        with self._lock:
            self.points[point_id] = {
                "point_id": point_id,
                "device_id": device_id,
                "domain": domain,
                "protocol": protocol,
                "raw_source": raw_source,
                "raw_value": raw_value,
                "value": value,
                "unit": unit,
                "access": access,
                "quality": "Normal",
                "timestamp": utc_now(),
                "local_time": local_hms(),
                "last_ok_epoch": now_ep,
            }

    def _mark_device_degraded(self, device_id: str):
        now_ep = time.time()
        with self._lock:
            for pt in self.points.values():
                if pt["device_id"] == device_id:
                    age = now_ep - pt["last_ok_epoch"]
                    pt["quality"] = "Comm Error" if age >= 6.0 else "Stale"

    def _poll_loop(self):
        cycle = 0
        while not self._stop.is_set():
            cycle += 1
            verbose = (cycle % 3 == 1)  # Log wire summary every ~6s to keep terminal crisp

            # 1) Poll Modbus TCP (PM2120 Power Meter)
            try:
                regs, req_b, resp_b = read_holding_registers(start_addr=3000, qty=8, timeout=1.0)
                v_ln = round(regs[0] * 0.1, 1)
                curr = round(regs[1] * 0.01, 2)
                kw = round(regs[2] * 0.1, 1)
                pf = round(regs[3] * 0.001, 3)
                freq = round(regs[4] * 0.01, 2)
                kwh = round(((regs[5] << 16) | regs[6]) * 0.1, 1)

                self._update_point("power.pm2120.voltage_ln", "PM2120-01", "Power", "Modbus TCP", "HR 3000 (uint16 × 0.1)", regs[0], v_ln, "V", "RO")
                self._update_point("power.pm2120.current_avg", "PM2120-01", "Power", "Modbus TCP", "HR 3001 (uint16 × 0.01)", regs[1], curr, "A", "RO")
                self._update_point("power.pm2120.active_power", "PM2120-01", "Power", "Modbus TCP", "HR 3002 (uint16 × 0.1)", regs[2], kw, "kW", "RO")
                self._update_point("power.pm2120.power_factor", "PM2120-01", "Power", "Modbus TCP", "HR 3003 (uint16 × 0.001)", regs[3], pf, "PF", "RO")
                self._update_point("power.pm2120.frequency", "PM2120-01", "Power", "Modbus TCP", "HR 3004 (uint16 × 0.01)", regs[4], freq, "Hz", "RO")
                self._update_point("power.pm2120.energy_kwh", "PM2120-01", "Power", "Modbus TCP", "HR 3005:3006 (uint32 × 0.1)", f"0x{regs[5]:04X}{regs[6]:04X}", kwh, "kWh", "RO")

                with self._lock:
                    self.raw_snapshots["modbus"] = {
                        "protocol": "Modbus TCP (FC 0x03)",
                        "endpoint": "127.0.0.1:15020",
                        "raw_registers": regs,
                        "req_hex": req_b.hex(" "),
                        "resp_hex": resp_b.hex(" "),
                        "note": "Raw 16-bit integers with NO units; DCIM applies WS2 register map & scaling.",
                    }
                if verbose:
                    self.log("MODBUS", f"Poll PM2120 FC=0x03 regs={regs[:4]} -> {v_ln}V, {curr}A, {kw}kW, PF={pf}")
                self._check_anomaly("pm2120_comm", False, "PM2120-01", "Modbus TCP", "")
                self._check_anomaly("pm2120_overcurrent", curr > 75.0, "PM2120-01", "Modbus TCP", f"Overcurrent detected: {curr} A (> 75 A)")
                self._check_anomaly("pm2120_vsag", v_ln < 205.0, "PM2120-01", "Modbus TCP", f"Voltage sag detected: {v_ln} V (< 205 V)")
            except Exception:
                self._mark_device_degraded("PM2120-01")
                self.log("MODBUS", "TIMEOUT polling PM2120-01 -> Data Quality marked Stale / Comm Error")
                self._check_anomaly("pm2120_comm", True, "PM2120-01", "Modbus TCP", "PM2120-01 communication lost (Modbus TCP timeout)")

            # 2) Poll BACnet/IP (Vertiv CDU / Chiller)
            try:
                bac_targets = [
                    (OBJ_ANALOG_INPUT, 1, "cooling.cdu.supply_temp", "RO"),
                    (OBJ_ANALOG_INPUT, 2, "cooling.cdu.return_temp", "RO"),
                    (OBJ_ANALOG_INPUT, 3, "cooling.cdu.flow_rate", "RO"),
                    (OBJ_ANALOG_INPUT, 4, "cooling.cdu.diff_pressure", "RO"),
                    (OBJ_ANALOG_INPUT, 5, "cooling.env.dew_point", "RO"),
                    (OBJ_ANALOG_VALUE, 1, "cooling.cdu.setpoint_temp", "RW (via Ctrl)"),
                    (OBJ_BINARY_INPUT, 1, "cooling.cdu.leak_detect", "RO"),
                ]
                raw_bac_list = []
                supply_t = 20.0
                return_t = 27.0
                for otype, inst, pid, acc in bac_targets:
                    obj, breq, bresp = read_bacnet_object(otype, inst, timeout=1.0)
                    src = f"{obj['object_type']}:{inst} ({obj['name']})"
                    self._update_point(pid, "CDU-01", "Cooling", "BACnet/IP", src, f"{obj['value']} {obj['unit']}", obj["value"], obj["unit"], acc)
                    if inst == 1 and otype == OBJ_ANALOG_INPUT:
                        supply_t = obj["value"]
                        raw_bac_list.append({"obj": src, "value": obj["value"], "unit": obj["unit"], "status": obj["status"], "req_hex": breq.hex(" ")})
                    elif inst in (2, 3) and otype == OBJ_ANALOG_INPUT:
                        if inst == 2:
                            return_t = obj["value"]
                        raw_bac_list.append({"obj": src, "value": obj["value"], "unit": obj["unit"], "status": obj["status"]})

                # Derived metric: Delta-T (WS2)
                delta_t = round(return_t - supply_t, 2)
                self._update_point("cooling.cdu.delta_t", "CDU-01", "Cooling", "Derived (WS2)", "return_temp - supply_temp", delta_t, delta_t, "°C", "RO")

                with self._lock:
                    self.raw_snapshots["bacnet"] = {
                        "protocol": "BACnet/IP (ASHRAE 135 ReadProperty)",
                        "endpoint": "127.0.0.1:14788 (UDP)",
                        "objects": raw_bac_list,
                        "note": "Self-describing Objects include Name, PresentValue, Engineering Units & StatusFlags.",
                    }
                if verbose:
                    self.log("BACNET", f"ReadProperty CDU-01 -> Supply={supply_t}°C, Return={return_t}°C, ΔT={delta_t}°C")
                self._check_anomaly("cdu_high_temp", supply_t > 24.5, "CDU-01", "BACnet/IP", f"CDU Supply Temp high: {supply_t}°C (> 24.5°C ASHRAE threshold)")
            except Exception:
                self._mark_device_degraded("CDU-01")

            # 3) Poll SNMPv2c (Rack UPS)
            try:
                oids = [OID_BATTERY_STATUS, OID_BATTERY_CHARGE, OID_INPUT_VOLTAGE, OID_OUTPUT_LOAD]
                res, sreq, sresp = snmp_get(oids, timeout=1.0)
                batt_st = res.get(OID_BATTERY_STATUS, 2)
                batt_chg = res.get(OID_BATTERY_CHARGE, 100)
                in_v = res.get(OID_INPUT_VOLTAGE, 220)
                load_pct = res.get(OID_OUTPUT_LOAD, 60)

                self._update_point("power.ups.output_load", "UPS-01", "Power", "SNMPv2c", f"OID {OID_OUTPUT_LOAD}", load_pct, load_pct, "%", "RO")
                self._update_point("power.ups.battery_charge", "UPS-01", "Power", "SNMPv2c", f"OID {OID_BATTERY_CHARGE}", batt_chg, batt_chg, "%", "RO")
                self._update_point("power.ups.input_voltage", "UPS-01", "Power", "SNMPv2c", f"OID {OID_INPUT_VOLTAGE}", in_v, in_v, "V", "RO")
                self._update_point("power.ups.battery_status", "UPS-01", "Power", "SNMPv2c", f"OID {OID_BATTERY_STATUS}", batt_st, "Normal" if batt_st == 2 else "Low", "state", "RO")

                with self._lock:
                    self.raw_snapshots["snmp"] = {
                        "protocol": "SNMPv2c (RFC 3416 GET + Trap)",
                        "endpoint": "127.0.0.1:11610 (UDP)",
                        "varbinds": res,
                        "req_hex": sreq.hex(" "),
                        "note": "MIB/OID tree polling (GET) complemented by asynchronous SNMPv2-Trap alerts.",
                    }
                if verbose:
                    self.log("SNMP", f"GET UPS-01 -> Load={load_pct}%, Battery={batt_chg}%, Input={in_v}V")
                self._check_anomaly("ups_overload", load_pct >= 90, "UPS-01", "SNMPv2c", f"UPS Output Load critical: {load_pct}% (>= 90%)")
            except Exception:
                self._mark_device_degraded("UPS-01")

            # Record time-series snapshot
            with self._lock:
                self.history.append({
                    "t": local_hms(),
                    "power_kw": self.points.get("power.pm2120.active_power", {}).get("value", 0),
                    "supply_temp": self.points.get("cooling.cdu.supply_temp", {}).get("value", 0),
                    "return_temp": self.points.get("cooling.cdu.return_temp", {}).get("value", 0),
                    "ups_load": self.points.get("power.ups.output_load", {}).get("value", 0),
                })

            time.sleep(2.0)

    def _check_anomaly(self, key: str, is_active: bool, device: str, protocol: str, msg: str):
        prev = self._active_anomalies.get(key, False)
        self._active_anomalies[key] = is_active
        if is_active and not prev:
            self._add_event("Platform Anomaly Event", protocol, device, "WARNING", msg)
            self.log("DCIM", f"[WS2 ANOMALY] {device}: {msg}")

    # --- Northbound Actions (RBAC + Audit + MQTT) ---

    def send_cooling_command(self, role: str, target_temp_c: float) -> Dict[str, Any]:
        if role not in ("operator", "admin"):
            self._add_audit(role, "COOLING_SETPOINT", "CDU-01", "DENIED (RBAC)", f"Role '{role}' lacks permission for cooling control")
            self.log("REST", f"RBAC DENIED: role='{role}' attempted cooling setpoint={target_temp_c}°C")
            return {"ok": False, "http_status": 403, "error": f"RBAC Forbidden: role '{role}' is read-only. Switch to 'operator' to send cooling commands."}

        with self._lock:
            self._cmd_seq += 1
            cmd_id = f"CMD-{self._cmd_seq:04d}"
            record = {
                "command_id": cmd_id,
                "device": "CDU-01",
                "role": role,
                "target_temp_c": round(float(target_temp_c), 1),
                "status": "Sent",
                "sent_time": local_hms(),
                "ack_time": "-",
                "completed_time": "-",
                "actual_temp_c": None,
                "reason": "Published via MQTT to Container Controller; awaiting safety interlock check...",
            }
            self.commands.insert(0, record)
            self.commands = self.commands[:30]

        self._add_audit(role, "COOLING_SETPOINT", "CDU-01", "SENT", f"{cmd_id}: target={target_temp_c}°C -> MQTT Container Controller")
        self.log("MQTT", f"TX {VirtualContainerController.TOPIC_CMD} | {cmd_id} target={target_temp_c}°C (by {role})")
        self.dcim_mqtt.publish(
            VirtualContainerController.TOPIC_CMD,
            {"command_id": cmd_id, "device": "CDU-01", "target_temp_c": float(target_temp_c), "operator_role": role},
        )
        return {"ok": True, "http_status": 202, "command": record}

    def attempt_power_command(self, role: str) -> Dict[str, Any]:
        """Enforces Red Line #1: Power devices are strictly monitor-only."""
        msg = "RED LINE #1 VIOLATION: Power devices (PM2120 / UPS / PDU) are strictly READ-ONLY in TECO DCIM MVP. Control endpoints are disabled by architecture."
        self._add_audit(role, "POWER_CONTROL", "PM2120-01", "BLOCKED (RED LINE #1)", msg)
        self.log("REST", f"BLOCKED power write attempt by '{role}' (Red Line #1: Power Read-Only)")
        return {"ok": False, "http_status": 403, "error": msg}

    def trigger_demo_action(self, action: str) -> Dict[str, Any]:
        if action == "ups_trap":
            self.snmp_ups.overload_fault = True
            self.snmp_ups.send_overload_trap()
            send_syslog(2, "ups-nmc-01", "CRITICAL: UPS-01 Output Load at 94% — approaching bypass limit")
            return {"ok": True, "message": "Triggered SNMPv2-Trap + RFC5424 Syslog (UPS Overload 94%)"}
        elif action == "toggle_pm2120_offline":
            self.modbus_meter.online = not self.modbus_meter.online
            state = "ONLINE" if self.modbus_meter.online else "OFFLINE (Comm Drop)"
            send_syslog(4 if not self.modbus_meter.online else 6, "teco-gateway-01", f"Modbus TCP link to PM2120-01 changed to {state}")
            self.log("MODBUS", f"Demo trigger: PM2120-01 set to {state}")
            return {"ok": True, "online": self.modbus_meter.online, "message": f"PM2120-01 is now {state}"}
        elif action == "thermal_spike":
            self.bacnet_cdu.thermal_fault = not self.bacnet_cdu.thermal_fault
            state = "ACTIVE (+5.5°C)" if self.bacnet_cdu.thermal_fault else "CLEARED"
            self.log("BACNET", f"Demo trigger: CDU Thermal Load Spike {state}")
            return {"ok": True, "thermal_fault": self.bacnet_cdu.thermal_fault, "message": f"Thermal Spike {state}"}
        elif action == "reset_all":
            self.modbus_meter.online = True
            self.modbus_meter.fault_mode = "normal"
            self.snmp_ups.overload_fault = False
            self.bacnet_cdu.thermal_fault = False
            self.bacnet_cdu.apply_controller_setpoint(20.0)
            send_syslog(6, "teco-dcim-demo", "All simulated devices reset to normal operating baseline")
            return {"ok": True, "message": "All simulators reset to normal baseline"}
        return {"ok": False, "message": f"Unknown action: {action}"}

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "timestamp": utc_now(),
                "local_time": local_hms(),
                "points": list(self.points.values()),
                "raw_snapshots": dict(self.raw_snapshots),
                "history": list(self.history),
                "events": list(self.events)[:25],
                "commands": list(self.commands)[:15],
                "audit_log": list(self.audit_log)[:20],
                "logs": list(self.logs)[:40],
                "sim_flags": {
                    "pm2120_online": self.modbus_meter.online,
                    "ups_overload": self.snmp_ups.overload_fault,
                    "thermal_fault": self.bacnet_cdu.thermal_fault,
                },
            }
