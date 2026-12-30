"""
Step 1 of Live Demo: CLI Raw Protocol Inspector.
Connects directly to the live localhost protocol sockets (Modbus TCP, BACnet/IP, SNMPv2c)
and prints raw wire-level frames & values side-by-side with the WS2 Canonical Data Model!

Run this in a second terminal while run_demo.py is running:
    python inspect_raw_protocols.py
"""

import json
import sys

from protocols.bacnet_ip import OBJ_ANALOG_INPUT, read_bacnet_object
from protocols.modbus_tcp import read_holding_registers
from protocols.snmp_v2c import OID_BATTERY_CHARGE, OID_INPUT_VOLTAGE, OID_OUTPUT_LOAD, snmp_get

C_BLUE = "\033[94m"
C_CYAN = "\033[96m"
C_YELLOW = "\033[93m"
C_GREEN = "\033[92m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_RST = "\033[0m"


def banner(title: str, color: str):
    print(f"\n{color}{C_BOLD}{'=' * 78}")
    print(f"  {title}")
    print(f"{'=' * 78}{C_RST}")


def main():
    print(f"\n{C_BOLD}TECO DCIM MVP — Live Heterogeneous Protocol Inspector{C_RST}")
    print(f"{C_DIM}Querying real localhost sockets: Modbus TCP (:15020), BACnet/IP (:14788), SNMPv2c (:11610){C_RST}")

    canonical_preview = []

    # 1. Modbus TCP
    banner("1. MODBUS TCP (127.0.0.1:15020) — Schneider PM2120 Power Meter [Read-Only]", C_BLUE)
    try:
        regs, req_b, resp_b = read_holding_registers(start_addr=3000, qty=6)
        print(f"  Raw Request  (MBAP + FC 0x03): {C_DIM}{req_b.hex(' ')}{C_RST}")
        print(f"  Raw Response (16-bit uint16) : {C_DIM}{resp_b.hex(' ')}{C_RST}")
        print(f"  Decoded Raw Integers [3000..3005]: {C_BOLD}{regs}{C_RST}")
        print(f"  -> Notice: NO names, NO units! Must apply WS2 Register Map:")
        print(f"     HR 3000 = {regs[0]} × 0.1   = {regs[0]*0.1:.1f} V   (Voltage L-N)")
        print(f"     HR 3001 = {regs[1]} × 0.01  = {regs[1]*0.01:.2f} A  (Current Avg)")
        print(f"     HR 3002 = {regs[2]} × 0.1   = {regs[2]*0.1:.1f} kW (Active Power)")
        canonical_preview.append({
            "point_id": "power.pm2120.voltage_ln",
            "protocol": "Modbus TCP",
            "raw": f"HR[3000]={regs[0]}",
            "value": round(regs[0] * 0.1, 1),
            "unit": "V",
            "access": "RO",
            "quality": "Normal",
        })
    except Exception as e:
        print(f"  [ERROR] Could not reach Modbus TCP server: {e}")
        print("  Tip: Make sure 'python run_demo.py' is running in another terminal first!")
        sys.exit(1)

    # 2. BACnet/IP
    banner("2. BACnet/IP (127.0.0.1:14788 UDP) — Vertiv CDU / Chiller [ASHRAE 135]", C_CYAN)
    obj1, breq, bresp = read_bacnet_object(OBJ_ANALOG_INPUT, 1)
    obj3, _, _ = read_bacnet_object(OBJ_ANALOG_INPUT, 3)
    print(f"  Raw Request  (BVLC+NPDU+ReadProperty): {C_DIM}{breq.hex(' ')}{C_RST}")
    print(f"  Object 1: {obj1['object_type']}:{obj1['instance']} | Name={C_BOLD}{obj1['name']}{C_RST} | Value={obj1['value']} {obj1['unit']} | Status={obj1['status']}")
    print(f"  Object 3: {obj3['object_type']}:{obj3['instance']} | Name={C_BOLD}{obj3['name']}{C_RST} | Value={obj3['value']} {obj3['unit']} | Status={obj3['status']}")
    print(f"  -> Notice: Self-describing Object with Name, Engineering Unit & StatusFlags!")
    canonical_preview.append({
        "point_id": "cooling.cdu.supply_temp",
        "protocol": "BACnet/IP",
        "raw": f"analog-input:1 ({obj1['value']} {obj1['unit']})",
        "value": obj1["value"],
        "unit": obj1["unit"],
        "access": "RO",
        "quality": "Normal",
    })

    # 3. SNMPv2c
    banner("3. SNMPv2c (127.0.0.1:11610 UDP) — Rack UPS NMC [RFC 3416 / UPS-MIB]", C_YELLOW)
    res, sreq, sresp = snmp_get([OID_OUTPUT_LOAD, OID_BATTERY_CHARGE, OID_INPUT_VOLTAGE])
    print(f"  Raw Request  (ASN.1 BER GetRequest): {C_DIM}{sreq[:36].hex(' ')} ... ({len(sreq)} bytes){C_RST}")
    for oid, val in res.items():
        print(f"  OID {oid:<26} = {C_BOLD}{val}{C_RST}")
    print(f"  -> Notice: Hierarchical OID tree; requires Vendor/Standard MIB to interpret!")
    canonical_preview.append({
        "point_id": "power.ups.output_load",
        "protocol": "SNMPv2c",
        "raw": f"OID {OID_OUTPUT_LOAD}={res[OID_OUTPUT_LOAD]}",
        "value": res[OID_OUTPUT_LOAD],
        "unit": "%",
        "access": "RO",
        "quality": "Normal",
    })

    # 4. Unified Canonical Data Model (WS2)
    banner("4. WS2 CANONICAL DATA MODEL — Unified Output for DCIM Platform & UI", C_GREEN)
    print(json.dumps(canonical_preview, indent=2, ensure_ascii=False))
    print(f"\n{C_GREEN}Next step:{C_RST} Open {C_BOLD}http://127.0.0.1:8080{C_RST} to view the full Mini-DCIM Dashboard & Cooling Feedback Loop!\n")


if __name__ == "__main__":
    main()
