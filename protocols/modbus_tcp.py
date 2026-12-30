"""
Real Modbus TCP (MBAP + PDU) Server & Client in pure Python stdlib.
Simulates a Schneider Electric PM2120 Power Meter (Read-Only per TECO DCIM Red Line #1).

Register Map (Holding Registers, FC 0x03):
  3000: Voltage L-N      (uint16, scale 0.1,   unit: V)    e.g. 2205 -> 220.5 V
  3001: Current Avg      (uint16, scale 0.01,  unit: A)    e.g. 4520 -> 45.20 A
  3002: Active Power     (uint16, scale 0.1,   unit: kW)   e.g. 298  -> 29.8 kW
  3003: Power Factor     (uint16, scale 0.001, unit: PF)   e.g. 965  -> 0.965
  3004: Frequency        (uint16, scale 0.01,  unit: Hz)   e.g. 6000 -> 60.00 Hz
  3005: Energy Hi (32b)  (uint16, upper 16 bits of kWh*10)
  3006: Energy Lo (32b)  (uint16, lower 16 bits of kWh*10)
  3007: Meter Status     (uint16, 0=OK, 1=OverCurrent, 2=VoltageSag)
"""

import math
import random
import socket
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple


class ModbusPowerMeterServer:
    """Modbus TCP Server simulating a Schneider PM2120 Power Meter."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 15020,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.log_cb = log_cb
        self.online = True
        self.fault_mode = "normal"  # normal | overcurrent | voltage_sag
        self.energy_kwh = 14825.4
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def _emit_log(self, msg: str):
        if self.log_cb:
            self.log_cb("MODBUS", msg)

    def _compute_registers(self) -> Dict[int, int]:
        t = time.time()
        with self._lock:
            self.energy_kwh += 0.012
            if self.fault_mode == "overcurrent":
                voltage = 219.2 + random.uniform(-0.4, 0.4)
                current = 88.5 + random.uniform(-1.0, 1.5)
                pf = 0.942
                status = 1
            elif self.fault_mode == "voltage_sag":
                voltage = 194.5 + random.uniform(-1.0, 1.0)
                current = 49.0 + random.uniform(-0.5, 0.5)
                pf = 0.955
                status = 2
            else:
                voltage = 220.4 + 0.6 * math.sin(t / 7.0) + random.uniform(-0.2, 0.2)
                current = 45.2 + 1.8 * math.sin(t / 11.0) + random.uniform(-0.3, 0.3)
                pf = 0.968 + random.uniform(-0.004, 0.004)
                status = 0

            # 3-phase approx active power (kW)
            active_kw = (3.0 * voltage * current * pf) / 1000.0
            freq = 60.00 + random.uniform(-0.04, 0.04)
            energy_x10 = int(self.energy_kwh * 10)
            energy_hi = (energy_x10 >> 16) & 0xFFFF
            energy_lo = energy_x10 & 0xFFFF

            return {
                3000: max(0, min(65535, int(round(voltage * 10)))),
                3001: max(0, min(65535, int(round(current * 100)))),
                3002: max(0, min(65535, int(round(active_kw * 10)))),
                3003: max(0, min(65535, int(round(pf * 1000)))),
                3004: max(0, min(65535, int(round(freq * 100)))),
                3005: energy_hi,
                3006: energy_lo,
                3007: status,
            }

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(8)
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True, name="ModbusTCP-Server")
        self._thread.start()
        self._emit_log(f"PM2120 Power Meter listening on TCP {self.host}:{self.port} (Read-Only)")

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
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket):
        with conn:
            conn.settimeout(2.0)
            try:
                req = conn.recv(1024)
                if not req or len(req) < 12:
                    return
                if not self.online:
                    # Simulate device communication drop (no response)
                    return

                tx_id, proto_id, length, unit_id, fc = struct.unpack("!HHHBB", req[:8])
                if proto_id != 0:
                    return

                # Red Line #1: Power meter is strictly READ-ONLY (only FC 0x03 allowed)
                if fc != 0x03:
                    # Modbus Exception: Illegal Function (0x01)
                    resp_pdu = struct.pack("!BB", fc | 0x80, 0x01)
                    mbap = struct.pack("!HHHB", tx_id, 0, len(resp_pdu) + 1, unit_id)
                    conn.sendall(mbap + resp_pdu)
                    self._emit_log(f"BLOCKED write/unsupported FC=0x{fc:02X} (Power Read-Only Red Line)")
                    return

                start_addr, qty = struct.unpack("!HH", req[8:12])
                regs = self._compute_registers()
                values = [regs.get(start_addr + i, 0) for i in range(qty)]
                byte_count = qty * 2
                resp_pdu = struct.pack("!BB", 0x03, byte_count) + struct.pack(f"!{qty}H", *values)
                mbap = struct.pack("!HHHB", tx_id, 0, len(resp_pdu) + 1, unit_id)
                conn.sendall(mbap + resp_pdu)
            except (OSError, struct.error):
                pass


def read_holding_registers(
    host: str = "127.0.0.1",
    port: int = 15020,
    unit_id: int = 1,
    start_addr: int = 3000,
    qty: int = 8,
    timeout: float = 1.5,
) -> Tuple[List[int], bytes, bytes]:
    """
    Real Modbus TCP Client (FC 0x03 Read Holding Registers).
    Returns: (register_values, raw_request_bytes, raw_response_bytes)
    """
    tx_id = random.randint(1, 65000)
    pdu = struct.pack("!BHH", 0x03, start_addr, qty)
    mbap = struct.pack("!HHHB", tx_id, 0x0000, len(pdu) + 1, unit_id)
    req = mbap + pdu

    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(req)
        resp = sock.recv(1024)
        if len(resp) < 9:
            raise TimeoutError("Modbus TCP: empty or truncated response (device offline)")
        r_tx, r_proto, r_len, r_unit, r_fc = struct.unpack("!HHHBB", resp[:8])
        if r_fc & 0x80:
            exc_code = resp[8]
            raise ValueError(f"Modbus Exception: FC=0x{r_fc:02X}, Code=0x{exc_code:02X}")
        byte_count = resp[8]
        count = byte_count // 2
        values = list(struct.unpack(f"!{count}H", resp[9 : 9 + byte_count]))
        return values, req, resp
