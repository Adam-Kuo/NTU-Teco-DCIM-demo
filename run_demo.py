"""
One-command launcher for the TECO DCIM MVP Live Protocol Demo.
Starts all real localhost protocol simulators, the DCIM collector, and the Web UI.
Zero external pip packages required (pure Python 3 stdlib)!
"""

import os
import sys
import time
import webbrowser

from dcim_core import TECO_DCIM_Platform
from web_server import start_web_server


def main():
    # Enable ANSI colors on Windows console
    if os.name == "nt":
        os.system("")

    print("=" * 78)
    print("  TECO x NTU DCIM MVP — Live Multi-Protocol Demo")
    print("  Protocols: Modbus TCP | BACnet/IP | SNMPv2c+Trap | MQTT 3.1.1 | Syslog | REST")
    print("=" * 78)

    platform = TECO_DCIM_Platform(print_terminal_logs=True)
    platform.start()
    server = start_web_server(platform, host="127.0.0.1", port=8080)

    print("\n  >> Web Dashboard : http://127.0.0.1:8080")
    print("  >> Raw CLI Tool  : python inspect_raw_protocols.py (run in a 2nd terminal)")
    print("  >> Press Ctrl+C to stop all simulators cleanly.\n")

    if "--no-browser" not in sys.argv:
        time.sleep(0.8)
        webbrowser.open("http://127.0.0.1:8080")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nShutting down TECO DCIM Demo...")
        server.shutdown()
        platform.stop()


if __name__ == "__main__":
    main()
