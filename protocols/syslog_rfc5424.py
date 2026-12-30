"""
Real RFC 5424 Syslog UDP Sender & Receiver in pure Python stdlib.
Used for native device / gateway event logging, kept distinct from DCIM platform anomaly alerts.
"""

import re
import socket
import threading
import time
from typing import Callable, Dict, Optional

SEVERITY_NAMES = {
    0: "EMERGENCY",
    1: "ALERT",
    2: "CRITICAL",
    3: "ERROR",
    4: "WARNING",
    5: "NOTICE",
    6: "INFO",
    7: "DEBUG",
}

RFC5424_RE = re.compile(r"^<(\d+)>1\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.*)$")


def send_syslog(
    severity: int,
    app_name: str,
    message: str,
    hostname: str = "teco-container-01",
    host: str = "127.0.0.1",
    port: int = 15140,
    facility: int = 16,  # local0
):
    """Send a genuine RFC 5424 Syslog UDP datagram."""
    pri = facility * 8 + severity
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    pkt = f"<{pri}>1 {ts} {hostname} {app_name} - - - {message}".encode("utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(pkt, (host, port))


class SyslogReceiver:
    """RFC 5424 Syslog UDP Receiver."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 15140,
        on_message: Optional[Callable[[Dict[str, str]], None]] = None,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self.host = host
        self.port = port
        self.on_message = on_message
        self.log_cb = log_cb
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True, name="Syslog-Rx")
        self._thread.start()
        if self.log_cb:
            self.log_cb("SYSLOG", f"RFC 5424 Syslog Receiver listening on UDP {self.host}:{self.port}")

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
            raw = data.decode("utf-8", errors="replace").strip()
            m = RFC5424_RE.match(raw)
            if m:
                pri = int(m.group(1))
                sev = pri % 8
                parsed = {
                    "severity": SEVERITY_NAMES.get(sev, "INFO"),
                    "severity_code": sev,
                    "timestamp": m.group(2),
                    "hostname": m.group(3),
                    "app": m.group(4),
                    "message": m.group(8),
                    "raw": raw,
                }
                if self.on_message:
                    self.on_message(parsed)
