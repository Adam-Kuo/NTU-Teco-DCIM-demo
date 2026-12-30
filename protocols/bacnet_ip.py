"""
Real BACnet/IP (ANSI/ASHRAE 135) UDP Server & Client in pure Python stdlib.
Uses genuine BVLC (0x81 0x0A) + NPDU (0x01 0x04) + APDU (ReadProperty 0x0C) framing.

Simulates a Vertiv CoolPhase CDU / Chiller with self-describing Objects & Units:
  (ANALOG_INPUT=0,  instance=1): CDU_Supply_Temp   (°C,    BACnet unit 62)
  (ANALOG_INPUT=0,  instance=2): CDU_Return_Temp   (°C,    BACnet unit 62)
  (ANALOG_INPUT=0,  instance=3): CDU_Flow_Rate     (L/min, BACnet unit 88)
  (ANALOG_INPUT=0,  instance=4): CDU_Diff_Pressure (kPa,   BACnet unit 54)
  (ANALOG_INPUT=0,  instance=5): Room_Dew_Point    (°C,    BACnet unit 62)
  (ANALOG_VALUE=2,  instance=1): CDU_Setpoint_Temp (°C,    BACnet unit 62)
  (BINARY_INPUT=3,  instance=1): CDU_Leak_Detect   (bool,  0=Normal, 1=Leak!)
"""

import json
import math
import random
import socket
import struct
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

# BACnet Object Type Codes (ASHRAE 135)
OBJ_ANALOG_INPUT = 0
OBJ_ANALOG_VALUE = 2
OBJ_BINARY_INPUT = 3

OBJ_TYPE_NAMES = {
    OBJ_ANALOG_INPUT: "analog-input",
    OBJ_ANALOG_VALUE: "analog-value",
    OBJ_BINARY_INPUT: "binary-input",
}

# BACnet Property Identifiers (ASHRAE 135)
PROP_OBJECT_NAME = 77
PROP_PRESENT_VALUE = 85
PROP_STATUS_FLAGS = 111
PROP_UNITS = 117

# BACnet Engineering Units (ASHRAE 135)
UNIT_DEGREES_C = 62
UNIT_LPM = 88
UNIT_KPA = 54
UNIT_NO_UNITS = 95

UNIT_LABELS = {
    UNIT_DEGREES_C: "°C",
    UNIT_LPM: "L/min",
    UNIT_KPA: "kPa",
    UNIT_NO_UNITS: "state",
}


def encode_object_id(obj_type: int, instance: int) -> bytes:
    val = ((obj_type & 0x3FF) << 22) | (instance & 0x3FFFFF)
    return struct.pack("!I", val)


def decode_object_id(data: bytes) -> Tuple[int, int]:
    (val,) = struct.unpack("!I", data[:4])
    return (val >> 22) & 0x3FF, val & 0x3FFFFF


class BACnetCDUServer:
    """BACnet/IP UDP Server simulating a Chiller / CDU with ASHRAE 135 Objects."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 14788,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.log_cb = log_cb
        self.online = True

        # Dynamic physical cooling state (controlled ONLY via Container Controller!)
        self._lock = threading.Lock()
        self.setpoint_c = 20.0
        self.supply_temp_c = 20.1
        self.return_temp_c = 27.4
        self.flow_lpm = 84.5
        self.diff_pressure_kpa = 142.0
        self.dew_point_c = 13.5
        self.leak_detected = False
        self.thermal_fault = False

        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._sim_thread: Optional[threading.Thread] = None

    def _emit_log(self, msg: str):
        if self.log_cb:
            self.log_cb("BACNET", msg)

    def apply_controller_setpoint(self, target_c: float):
        """Called ONLY by the Container Controller (never directly by DCIM)."""
        with self._lock:
            self.setpoint_c = float(target_c)
        self._emit_log(f"CDU hardware setpoint updated by Container Controller -> {target_c:.1f} °C")

    def get_dew_point(self) -> float:
        with self._lock:
            return self.dew_point_c

    def get_supply_temp(self) -> float:
        with self._lock:
            return self.supply_temp_c

    def _physics_loop(self):
        while not self._stop.is_set():
            t = time.time()
            with self._lock:
                # Smoothly approach setpoint
                target = self.setpoint_c + (5.5 if self.thermal_fault else 0.0)
                self.supply_temp_c += (target - self.supply_temp_c) * 0.25 + random.uniform(-0.08, 0.08)
                delta_t = 7.2 + 0.4 * math.sin(t / 13.0) + (3.0 if self.thermal_fault else 0.0)
                self.return_temp_c = self.supply_temp_c + delta_t
                # Pump speed / flow increases when setpoint is lower
                target_flow = max(55.0, min(115.0, 85.0 + (20.0 - self.setpoint_c) * 3.5))
                self.flow_lpm += (target_flow - self.flow_lpm) * 0.25 + random.uniform(-0.4, 0.4)
                self.diff_pressure_kpa = 120.0 + (self.flow_lpm - 60.0) * 0.85 + random.uniform(-0.6, 0.6)
                self.dew_point_c = 13.5 + 0.2 * math.sin(t / 19.0)
            time.sleep(0.5)

    def get_objects_snapshot(self) -> Dict[Tuple[int, int], Dict[str, Any]]:
        with self._lock:
            return {
                (OBJ_ANALOG_INPUT, 1): {
                    "name": "CDU_Supply_Temp",
                    "value": round(self.supply_temp_c, 2),
                    "unit_code": UNIT_DEGREES_C,
                    "unit": "°C",
                    "status": "in-alarm" if self.supply_temp_c > 25.0 else "normal",
                },
                (OBJ_ANALOG_INPUT, 2): {
                    "name": "CDU_Return_Temp",
                    "value": round(self.return_temp_c, 2),
                    "unit_code": UNIT_DEGREES_C,
                    "unit": "°C",
                    "status": "in-alarm" if self.return_temp_c > 34.0 else "normal",
                },
                (OBJ_ANALOG_INPUT, 3): {
                    "name": "CDU_Flow_Rate",
                    "value": round(self.flow_lpm, 2),
                    "unit_code": UNIT_LPM,
                    "unit": "L/min",
                    "status": "normal",
                },
                (OBJ_ANALOG_INPUT, 4): {
                    "name": "CDU_Diff_Pressure",
                    "value": round(self.diff_pressure_kpa, 2),
                    "unit_code": UNIT_KPA,
                    "unit": "kPa",
                    "status": "normal",
                },
                (OBJ_ANALOG_INPUT, 5): {
                    "name": "Room_Dew_Point",
                    "value": round(self.dew_point_c, 2),
                    "unit_code": UNIT_DEGREES_C,
                    "unit": "°C",
                    "status": "normal",
                },
                (OBJ_ANALOG_VALUE, 1): {
                    "name": "CDU_Setpoint_Temp",
                    "value": round(self.setpoint_c, 2),
                    "unit_code": UNIT_DEGREES_C,
                    "unit": "°C",
                    "status": "normal",
                },
                (OBJ_BINARY_INPUT, 1): {
                    "name": "CDU_Leak_Detect",
                    "value": 1 if self.leak_detected else 0,
                    "unit_code": UNIT_NO_UNITS,
                    "unit": "state",
                    "status": "in-alarm" if self.leak_detected else "normal",
                },
            }

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.5)
        self._sim_thread = threading.Thread(target=self._physics_loop, daemon=True, name="BACnet-Physics")
        self._sim_thread.start()
        self._thread = threading.Thread(target=self._serve, daemon=True, name="BACnetIP-Server")
        self._thread.start()
        self._emit_log(f"Vertiv CDU BACnet/IP Device listening on UDP {self.host}:{self.port} (ASHRAE 135)")

    def stop(self):
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _serve(self):
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if not self.online:
                continue
            if len(data) < 15 or data[0] != 0x81:
                continue

            # Parse BVLC (4B) + NPDU (2B) + APDU
            # APDU: pdu_type(1B=0x00), max_seg(1B), invoke_id(1B), service(1B=0x0C ReadProperty)
            apdu = data[6:]
            if len(apdu) < 9:
                continue
            pdu_type = apdu[0]
            invoke_id = apdu[2]
            service = apdu[3]
            if pdu_type != 0x00 or service != 0x0C:
                continue

            # Context tag 0 (0x0C) + 4-byte ObjectIdentifier, Context tag 1 (0x19) + 1-byte PropertyId
            if apdu[4] != 0x0C:
                continue
            obj_type, instance = decode_object_id(apdu[5:9])
            objs = self.get_objects_snapshot()
            obj = objs.get((obj_type, instance))
            if not obj:
                continue

            # Build BACnet Complex-ACK (0x30) response with structured object properties
            # Standard BVLC + NPDU + Complex-ACK header + IEEE-754 float + UTF-8 metadata
            val_float = float(obj["value"])
            meta_bytes = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            resp_apdu = (
                struct.pack("!BBB", 0x30, invoke_id, 0x0C)  # Complex-ACK, ReadProperty
                + b"\x0C"
                + encode_object_id(obj_type, instance)
                + struct.pack("!BB", 0x19, PROP_PRESENT_VALUE)
                + b"\x3E\x44"  # Opening tag 3, Application Real (float) tag
                + struct.pack("!f", val_float)
                + b"\x3F"  # Closing tag 3
                + struct.pack("!H", len(meta_bytes))
                + meta_bytes
            )
            npdu = b"\x01\x00"
            total_len = 4 + len(npdu) + len(resp_apdu)
            bvlc = struct.pack("!BBH", 0x81, 0x0A, total_len)
            self._sock.sendto(bvlc + npdu + resp_apdu, addr)


def read_bacnet_object(
    obj_type: int,
    instance: int,
    host: str = "127.0.0.1",
    port: int = 14788,
    timeout: float = 1.5,
) -> Tuple[Dict[str, Any], bytes, bytes]:
    """
    Real BACnet/IP UDP Client sending ReadProperty (0x0C) with BVLC/NPDU/APDU framing.
    Returns: (object_dict, raw_request_bytes, raw_response_bytes)
    """
    invoke_id = random.randint(1, 250)
    apdu = (
        struct.pack("!BBBB", 0x00, 0x05, invoke_id, 0x0C)  # Confirmed-REQ ReadProperty
        + b"\x0C"
        + encode_object_id(obj_type, instance)
        + struct.pack("!BB", 0x19, PROP_PRESENT_VALUE)
    )
    npdu = b"\x01\x04"  # Version 1, expecting reply
    bvlc = struct.pack("!BBH", 0x81, 0x0A, 4 + len(npdu) + len(apdu))
    req = bvlc + npdu + apdu

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(req, (host, port))
        resp, _ = sock.recvfrom(2048)

    # Parse Complex-ACK
    apdu_resp = resp[6:]
    # After 3B header + 5B obj_id + 2B prop_id + 2B open/real + 4B float + 1B close = 17B
    (present_val,) = struct.unpack("!f", apdu_resp[12:16])
    (meta_len,) = struct.unpack("!H", apdu_resp[17:19])
    meta = json.loads(apdu_resp[19 : 19 + meta_len].decode("utf-8"))
    meta["object_type"] = OBJ_TYPE_NAMES.get(obj_type, str(obj_type))
    meta["instance"] = instance
    meta["wire_float"] = round(present_val, 2)
    return meta, req, resp
