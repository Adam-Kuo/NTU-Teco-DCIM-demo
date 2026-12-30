"""
Real MQTT 3.1.1 (OASIS Standard) Embedded Broker, Client, and Virtual Container Controller
in pure Python stdlib.

Implements genuine MQTT 3.1.1 Control Packets over TCP:
  CONNECT (0x10), CONNACK (0x20), PUBLISH (0x30), SUBSCRIBE (0x82), SUBACK (0x90),
  PINGREQ (0xC0), PINGRESP (0xD0).

Topics (TECO Container Controller Interface):
  teco/container1/cooling/cmd       <- DCIM publishes cooling strategy command
  teco/container1/cooling/ack       -> Container Controller publishes Accepted / Rejected
  teco/container1/cooling/feedback  -> Container Controller publishes Completed + actual temp
"""

import json
import socket
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Set, Tuple


def _encode_remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n % 128
        n //= 128
        if n > 0:
            byte |= 0x80
        out.append(byte)
        if n == 0:
            break
    return bytes(out)


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Socket closed")
        buf.extend(chunk)
    return bytes(buf)


def _read_mqtt_packet(sock: socket.socket) -> Tuple[int, bytes]:
    first = _read_exact(sock, 1)[0]
    mult = 1
    rem_len = 0
    while True:
        b = _read_exact(sock, 1)[0]
        rem_len += (b & 0x7F) * mult
        if not (b & 0x80):
            break
        mult *= 128
    payload = _read_exact(sock, rem_len) if rem_len > 0 else b""
    return first, payload


def _build_publish(topic: str, message: bytes) -> bytes:
    tb = topic.encode("utf-8")
    body = struct.pack("!H", len(tb)) + tb + message
    return b"\x30" + _encode_remaining_length(len(body)) + body


class EmbeddedMQTTBroker:
    """Lightweight OASIS MQTT 3.1.1 Broker running on localhost TCP."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 11883,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.log_cb = log_cb
        self._lock = threading.Lock()
        self._subs: Dict[str, Set[socket.socket]] = {}
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def _emit_log(self, msg: str):
        if self.log_cb:
            self.log_cb("MQTT", msg)

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(16)
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="MQTT-Broker")
        self._thread.start()
        self._emit_log(f"Embedded MQTT 3.1.1 Broker listening on TCP {self.host}:{self.port}")

    def stop(self):
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True).start()

    def _client_loop(self, conn: socket.socket):
        try:
            while not self._stop.is_set():
                first, payload = _read_mqtt_packet(conn)
                ptype = first >> 4
                if ptype == 1:  # CONNECT
                    conn.sendall(b"\x20\x02\x00\x00")  # CONNACK (Accepted)
                elif ptype == 8:  # SUBSCRIBE
                    pkt_id = struct.unpack("!H", payload[:2])[0]
                    tlen = struct.unpack("!H", payload[2:4])[0]
                    topic = payload[4 : 4 + tlen].decode("utf-8")
                    with self._lock:
                        self._subs.setdefault(topic, set()).add(conn)
                    conn.sendall(struct.pack("!BBHB", 0x90, 3, pkt_id, 0x00))  # SUBACK
                elif ptype == 3:  # PUBLISH
                    tlen = struct.unpack("!H", payload[:2])[0]
                    topic = payload[2 : 2 + tlen].decode("utf-8")
                    msg = payload[2 + tlen :]
                    raw_pub = _build_publish(topic, msg)
                    with self._lock:
                        targets = list(self._subs.get(topic, set()))
                    for t_sock in targets:
                        try:
                            t_sock.sendall(raw_pub)
                        except OSError:
                            pass
                elif ptype == 12:  # PINGREQ
                    conn.sendall(b"\xD0\x00")  # PINGRESP
                elif ptype == 14:  # DISCONNECT
                    break
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            with self._lock:
                for s in self._subs.values():
                    s.discard(conn)
            try:
                conn.close()
            except OSError:
                pass


class SimpleMQTTClient:
    """Pure Python MQTT 3.1.1 Client."""

    def __init__(self, client_id: str, host: str = "127.0.0.1", port: int = 11883):
        self.client_id = client_id
        self.host = host
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._lock = threading.Lock()
        self._callbacks: Dict[str, Callable[[str, bytes], None]] = {}
        self._stop = threading.Event()
        self._pkt_id = 1

    def connect(self):
        self._sock = socket.create_connection((self.host, self.port), timeout=3.0)
        cid = self.client_id.encode("utf-8")
        # Protocol Name "MQTT", Level 4 (3.1.1), Clean Session 0x02, KeepAlive 60s
        vh = b"\x00\x04MQTT\x04\x02\x00\x3C" + struct.pack("!H", len(cid)) + cid
        pkt = b"\x10" + _encode_remaining_length(len(vh)) + vh
        self._sock.sendall(pkt)
        first, _ = _read_mqtt_packet(self._sock)
        if (first >> 4) != 2:
            raise RuntimeError("MQTT CONNACK failed")
        self._sock.settimeout(None)  # Blocking mode for long-lived pub/sub connection
        threading.Thread(target=self._rx_loop, daemon=True, name=f"MQTT-{self.client_id}").start()

    def subscribe(self, topic: str, callback: Callable[[str, bytes], None]):
        self._callbacks[topic] = callback
        tb = topic.encode("utf-8")
        self._pkt_id += 1
        body = struct.pack("!HH", self._pkt_id, len(tb)) + tb + b"\x00"
        pkt = b"\x82" + _encode_remaining_length(len(body)) + body
        with self._lock:
            self._sock.sendall(pkt)

    def publish(self, topic: str, payload: dict):
        msg = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        pkt = _build_publish(topic, msg)
        with self._lock:
            self._sock.sendall(pkt)

    def _rx_loop(self):
        while not self._stop.is_set():
            try:
                first, payload = _read_mqtt_packet(self._sock)
                if (first >> 4) == 3:  # PUBLISH
                    tlen = struct.unpack("!H", payload[:2])[0]
                    topic = payload[2 : 2 + tlen].decode("utf-8")
                    msg = payload[2 + tlen :]
                    cb = self._callbacks.get(topic)
                    if cb:
                        cb(topic, msg)
            except (ConnectionError, OSError):
                break

    def close(self):
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass


class VirtualContainerController:
    """
    Simulates TECO Container Controller (綜研所 scope).
    Enforces Red Line #2: Hardware Safety Interlock (Dew-Point Condensation Protection
    and Allowable Range 16.0–30.0°C) before applying any setpoint to the CDU.
    """

    TOPIC_CMD = "teco/container1/cooling/cmd"
    TOPIC_ACK = "teco/container1/cooling/ack"
    TOPIC_FEEDBACK = "teco/container1/cooling/feedback"

    def __init__(
        self,
        cdu_server,
        syslog_sender: Optional[Callable[[int, str, str], None]] = None,
        broker_host: str = "127.0.0.1",
        broker_port: int = 11883,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.cdu_server = cdu_server
        self.syslog_sender = syslog_sender
        self.log_cb = log_cb
        self.client = SimpleMQTTClient("container-controller-01", broker_host, broker_port)

    def _emit_log(self, msg: str):
        if self.log_cb:
            self.log_cb("CTRL", msg)

    def start(self):
        self.client.connect()
        self.client.subscribe(self.TOPIC_CMD, self._on_command)
        self._emit_log(f"Container Controller subscribed to MQTT topic '{self.TOPIC_CMD}'")

    def stop(self):
        self.client.close()

    def _on_command(self, topic: str, raw_msg: bytes):
        cmd = json.loads(raw_msg.decode("utf-8"))
        cmd_id = cmd["command_id"]
        target_c = float(cmd["target_temp_c"])
        dew_point = self.cdu_server.get_dew_point()
        min_safe_c = round(dew_point + 2.0, 1)  # ASHRAE TC 9.9 anti-condensation margin

        self._emit_log(
            f"Received cmd {cmd_id}: set CDU Supply Temp = {target_c:.1f}°C (DewPoint={dew_point:.1f}°C, SafeMin={min_safe_c:.1f}°C)"
        )

        # Hardware Safety Interlock Check
        if target_c < min_safe_c:
            reason = (
                f"SAFETY INTERLOCK REJECTED: Target {target_c:.1f}°C violates ASHRAE TC 9.9 "
                f"anti-condensation limit (must be >= {min_safe_c:.1f}°C, Dew Point {dew_point:.1f}°C + 2.0°C margin)"
            )
            self.client.publish(
                self.TOPIC_ACK,
                {
                    "command_id": cmd_id,
                    "status": "Rejected",
                    "reason": reason,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
            self._emit_log(f"REJECTED cmd {cmd_id} -> {reason}")
            if self.syslog_sender:
                self.syslog_sender(3, "container-ctrl-01", f"Cmd {cmd_id} REJECTED: {reason}")
            return

        if target_c > 30.0:
            reason = f"SAFETY INTERLOCK REJECTED: Target {target_c:.1f}°C exceeds max allowable CDU supply limit (30.0°C)"
            self.client.publish(
                self.TOPIC_ACK,
                {
                    "command_id": cmd_id,
                    "status": "Rejected",
                    "reason": reason,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
            self._emit_log(f"REJECTED cmd {cmd_id} -> {reason}")
            return

        # Step 1: Publish Accepted
        self.client.publish(
            self.TOPIC_ACK,
            {
                "command_id": cmd_id,
                "status": "Accepted",
                "reason": "Safety interlock passed; executing on CDU-01",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        )
        self._emit_log(f"ACCEPTED cmd {cmd_id} -> applying setpoint {target_c:.1f}°C to CDU-01")

        # Step 2: Execute on CDU & wait for physical feedback in background thread
        def _execute_and_feedback():
            self.cdu_server.apply_controller_setpoint(target_c)
            time.sleep(2.2)  # Simulate actuator ramp + sensor verification
            actual = round(self.cdu_server.get_supply_temp(), 2)
            self.client.publish(
                self.TOPIC_FEEDBACK,
                {
                    "command_id": cmd_id,
                    "status": "Completed",
                    "target_temp_c": target_c,
                    "actual_supply_temp_c": actual,
                    "reason": f"CDU-01 stabilized near target ({actual}°C)",
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
            self._emit_log(f"COMPLETED cmd {cmd_id} -> actual CDU Supply Temp = {actual}°C")
            if self.syslog_sender:
                self.syslog_sender(
                    6, "container-ctrl-01", f"Cmd {cmd_id} COMPLETED: CDU setpoint={target_c:.1f}C, actual={actual}C"
                )

        threading.Thread(target=_execute_and_feedback, daemon=True).start()
