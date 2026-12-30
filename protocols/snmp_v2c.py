"""
Real SNMPv2c (RFC 3416) ASN.1 BER Agent, Client, and Trap Sender/Receiver in pure Python stdlib.
Simulates a Rack UPS Network Management Card (UPS-MIB, RFC 1628).

Standard UPS-MIB OIDs:
  1.3.6.1.2.1.33.1.2.1.0    upsBatteryStatus       (2=Normal, 3=Low, 4=Depleted)
  1.3.6.1.2.1.33.1.2.4.0    upsEstimatedChargeRem  (%, integer)
  1.3.6.1.2.1.33.1.3.3.1.3.1 upsInputVoltage       (RMS Volts, integer)
  1.3.6.1.2.1.33.1.4.4.1.5.1 upsOutputPercentLoad  (%, integer)
"""

import math
import random
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


# --- Minimal ASN.1 BER Encoder / Decoder for SNMPv2c ---

def _ber_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _ber_tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _ber_len(len(value)) + value


def ber_int(val: int) -> bytes:
    if val == 0:
        b = b"\x00"
    else:
        length = (val.bit_length() + 8) // 8
        b = val.to_bytes(length, "big", signed=True)
    return _ber_tlv(0x02, b)


def ber_octet_str(s: str) -> bytes:
    return _ber_tlv(0x04, s.encode("utf-8"))


def ber_null() -> bytes:
    return b"\x05\x00"


def ber_oid(oid_str: str) -> bytes:
    parts = [int(x) for x in oid_str.strip(".").split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        if p == 0:
            out.append(0)
        else:
            chunks = []
            while p > 0:
                chunks.append(p & 0x7F)
                p >>= 7
            chunks.reverse()
            for i, c in enumerate(chunks):
                out.append(c | (0x80 if i < len(chunks) - 1 else 0))
    return _ber_tlv(0x06, bytes(out))


def ber_seq(items: bytes) -> bytes:
    return _ber_tlv(0x30, items)


def _decode_tlv(data: bytes, offset: int = 0) -> Tuple[int, bytes, int]:
    tag = data[offset]
    offset += 1
    first = data[offset]
    offset += 1
    if first < 0x80:
        length = first
    else:
        num = first & 0x7F
        length = int.from_bytes(data[offset : offset + num], "big")
        offset += num
    val = data[offset : offset + length]
    return tag, val, offset + length


def decode_oid(val: bytes) -> str:
    parts = [val[0] // 40, val[0] % 40]
    acc = 0
    for b in val[1:]:
        acc = (acc << 7) | (b & 0x7F)
        if not (b & 0x80):
            parts.append(acc)
            acc = 0
    return ".".join(str(p) for p in parts)


def decode_snmp_packet(data: bytes) -> Dict[str, Any]:
    _, seq_body, _ = _decode_tlv(data, 0)
    _, ver_b, off = _decode_tlv(seq_body, 0)
    _, comm_b, off = _decode_tlv(seq_body, off)
    pdu_tag, pdu_body, _ = _decode_tlv(seq_body, off)

    _, req_id_b, poff = _decode_tlv(pdu_body, 0)
    _, err_st_b, poff = _decode_tlv(pdu_body, poff)
    _, err_ix_b, poff = _decode_tlv(pdu_body, poff)
    _, vblist_b, _ = _decode_tlv(pdu_body, poff)

    varbinds: List[Tuple[str, Any]] = []
    voff = 0
    while voff < len(vblist_b):
        _, vb_b, voff = _decode_tlv(vblist_b, voff)
        _, oid_b, boff = _decode_tlv(vb_b, 0)
        vtag, val_b, _ = _decode_tlv(vb_b, boff)
        oid_s = decode_oid(oid_b)
        if vtag == 0x02:
            val: Any = int.from_bytes(val_b, "big", signed=True)
        elif vtag == 0x04:
            val = val_b.decode("utf-8", errors="replace")
        elif vtag == 0x06:
            val = decode_oid(val_b)
        else:
            val = None
        varbinds.append((oid_s, val))

    return {
        "version": int.from_bytes(ver_b, "big"),
        "community": comm_b.decode("utf-8", errors="replace"),
        "pdu_type": pdu_tag,
        "request_id": int.from_bytes(req_id_b, "big", signed=True),
        "varbinds": varbinds,
    }


def build_snmp_packet(
    pdu_tag: int,
    request_id: int,
    varbinds: List[Tuple[str, Any]],
    community: str = "public",
) -> bytes:
    vb_bytes = b""
    for oid_s, val in varbinds:
        if val is None:
            enc_v = ber_null()
        elif isinstance(val, int):
            enc_v = ber_int(val)
        elif isinstance(val, str) and val.startswith("OID:"):
            enc_v = ber_oid(val[4:])
        else:
            enc_v = ber_octet_str(str(val))
        vb_bytes += ber_seq(ber_oid(oid_s) + enc_v)

    pdu_body = ber_int(request_id) + ber_int(0) + ber_int(0) + ber_seq(vb_bytes)
    pdu = _ber_tlv(pdu_tag, pdu_body)
    return ber_seq(ber_int(1) + ber_octet_str(community) + pdu)  # version 1 = SNMPv2c


# Standard UPS-MIB OIDs
OID_BATTERY_STATUS = "1.3.6.1.2.1.33.1.2.1.0"
OID_BATTERY_CHARGE = "1.3.6.1.2.1.33.1.2.4.0"
OID_INPUT_VOLTAGE = "1.3.6.1.2.1.33.1.3.3.1.3.1"
OID_OUTPUT_LOAD = "1.3.6.1.2.1.33.1.4.4.1.5.1"
OID_TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
OID_UPS_OVERLOAD_TRAP = "1.3.6.1.2.1.33.2.0.3"
OID_TRAP_DETAIL = "1.3.6.1.4.1.99999.1.1.0"


class SNMPUPSAgent:
    """SNMPv2c UDP Agent simulating a Rack UPS Network Management Card."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 11610,
        trap_port: int = 11620,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.trap_port = trap_port
        self.log_cb = log_cb
        self.online = True
        self.overload_fault = False
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def _emit_log(self, msg: str):
        if self.log_cb:
            self.log_cb("SNMP", msg)

    def _current_mib(self) -> Dict[str, int]:
        t = time.time()
        if self.overload_fault:
            return {
                OID_BATTERY_STATUS: 3,  # batteryLow
                OID_BATTERY_CHARGE: 78,
                OID_INPUT_VOLTAGE: 218,
                OID_OUTPUT_LOAD: 94,  # Overload!
            }
        return {
            OID_BATTERY_STATUS: 2,  # batteryNormal
            OID_BATTERY_CHARGE: 100,
            OID_INPUT_VOLTAGE: int(round(221 + math.sin(t / 9.0))),
            OID_OUTPUT_LOAD: int(round(62 + 3 * math.sin(t / 12.0) + random.uniform(-1, 1))),
        }

    def send_overload_trap(self, detail: str = "UPS-01 Output Load exceeded 90% threshold (94%)"):
        """Send a real SNMPv2-Trap (0xA7) UDP packet to DCIM Trap Receiver."""
        pkt = build_snmp_packet(
            pdu_tag=0xA7,
            request_id=random.randint(1000, 99999),
            varbinds=[
                (OID_TRAP_OID, f"OID:{OID_UPS_OVERLOAD_TRAP}"),
                (OID_OUTPUT_LOAD, 94),
                (OID_TRAP_DETAIL, detail),
            ],
        )
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(pkt, (self.host, self.trap_port))
        self._emit_log(f"Sent SNMPv2-Trap (0xA7) -> UDP {self.host}:{self.trap_port} | {detail}")

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True, name="SNMP-Agent")
        self._thread.start()
        self._emit_log(f"UPS SNMPv2c Agent listening on UDP {self.host}:{self.port} (UPS-MIB)")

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
            try:
                req = decode_snmp_packet(data)
                if req["pdu_type"] != 0xA0:  # GetRequest
                    continue
                mib = self._current_mib()
                resp_vbs = [(oid, mib.get(oid, 0)) for oid, _ in req["varbinds"]]
                resp = build_snmp_packet(0xA2, req["request_id"], resp_vbs, req["community"])
                self._sock.sendto(resp, addr)
            except Exception:
                pass


class SNMPTrapReceiver:
    """Listens on UDP for incoming SNMPv2-Trap (0xA7) packets."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 11620,
        on_trap: Optional[Callable[[Dict[str, Any]], None]] = None,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.on_trap = on_trap
        self.log_cb = log_cb
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True, name="SNMP-TrapRx")
        self._thread.start()
        if self.log_cb:
            self.log_cb("SNMP", f"SNMP Trap Receiver listening on UDP {self.host}:{self.port}")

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
                data, _ = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                pkt = decode_snmp_packet(data)
                if pkt["pdu_type"] == 0xA7 and self.on_trap:
                    self.on_trap(pkt)
            except Exception:
                pass


def snmp_get(
    oids: List[str],
    host: str = "127.0.0.1",
    port: int = 11610,
    community: str = "public",
    timeout: float = 1.5,
) -> Tuple[Dict[str, Any], bytes, bytes]:
    """Real SNMPv2c GetRequest (0xA0) client. Returns (oid_map, raw_req, raw_resp)."""
    req_id = random.randint(1000, 65000)
    req = build_snmp_packet(0xA0, req_id, [(o, None) for o in oids], community)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(req, (host, port))
        resp, _ = sock.recvfrom(2048)
    decoded = decode_snmp_packet(resp)
    return {oid: val for oid, val in decoded["varbinds"]}, req, resp
