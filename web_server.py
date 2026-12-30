"""
Northbound HTTPS/HTTP REST API (WS5) + Embedded Offline Mini-DCIM Web Dashboard.
Zero external CDN or pip dependencies — works 100% offline on any laptop!
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from dcim_core import TECO_DCIM_Platform

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TECO DCIM MVP — Live Multi-Protocol Demo</title>
<style>
  :root {
    --bg: #f4f7fb; --card: #ffffff; --border: #dce4f0;
    --navy: #0f2a4a; --blue: #1d63dc; --teal: #0e9f9f;
    --orange: #d97706; --red: #dc2626; --green: #16a34a; --muted: #5b6b82;
  }
  * { box-sizing: border-box; font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
  body { margin: 0; background: var(--bg); color: #1a2433; font-size: 14px; }
  header {
    background: var(--navy); color: #fff; padding: 14px 24px;
    display: flex; align-items: center; justify-content: space-between;
    box-shadow: 0 2px 8px rgba(15,42,74,.18);
  }
  header h1 { margin: 0; font-size: 18px; letter-spacing: .3px; }
  header .sub { font-size: 12px; color: #a7c4e8; margin-top: 2px; }
  .header-right { display: flex; align-items: center; gap: 14px; }
  .role-box {
    background: rgba(255,255,255,.12); padding: 6px 12px; border-radius: 6px;
    display: flex; align-items: center; gap: 8px; font-size: 12px;
  }
  select { padding: 4px 8px; border-radius: 4px; border: 1px solid #8fb2df; font-weight: 600; }
  .pill { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
  .p-modbus { background: #dbeafe; color: #1e40af; }
  .p-bacnet { background: #cffafe; color: #155e75; }
  .p-snmp   { background: #fef3c7; color: #92400e; }
  .p-mqtt   { background: #f3e8ff; color: #6b21a8; }
  .p-syslog { background: #fee2e2; color: #991b1b; }
  .p-derived{ background: #e2e8f0; color: #334155; }
  .q-normal { background: #dcfce7; color: #166534; }
  .q-stale  { background: #fef3c7; color: #92400e; }
  .q-error  { background: #fee2e2; color: #991b1b; }
  .st-sent      { background: #e0f2fe; color: #075985; }
  .st-accepted  { background: #fef3c7; color: #92400e; }
  .st-completed { background: #dcfce7; color: #166534; }
  .st-rejected  { background: #fee2e2; color: #991b1b; }

  main { max-width: 1420px; margin: 18px auto; padding: 0 20px 30px; }
  .demo-bar {
    background: #fff; border: 1px solid var(--border); border-left: 4px solid var(--blue);
    border-radius: 8px; padding: 12px 16px; margin-bottom: 16px;
    display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
  }
  .demo-bar strong { color: var(--navy); margin-right: 4px; }
  button {
    cursor: pointer; border: 1px solid transparent; border-radius: 6px;
    padding: 7px 13px; font-weight: 600; font-size: 12.5px; transition: .15s;
  }
  .btn-primary { background: var(--blue); color: #fff; }
  .btn-primary:hover { background: #174fb5; }
  .btn-warn { background: #fff7ed; color: #b45309; border-color: #fdba74; }
  .btn-warn:hover { background: #ffedd5; }
  .btn-danger { background: #fef2f2; color: #b91c1c; border-color: #fca5a5; }
  .btn-danger:hover { background: #fee2e2; }
  .btn-ghost { background: #f1f5f9; color: #334155; border-color: #cbd5e1; }
  .btn-ghost:hover { background: #e2e8f0; }

  .kpi-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 16px; }
  .kpi {
    background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 14px 16px;
  }
  .kpi .label { font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; }
  .kpi .val { font-size: 26px; font-weight: 700; color: var(--navy); margin: 6px 0 4px; }
  .kpi .meta { font-size: 11.5px; color: var(--muted); }

  .grid-2 { display: grid; grid-template-columns: 1.35fr 1fr; gap: 16px; margin-bottom: 16px; }
  .grid-eq { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 8px;
    padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,.03);
  }
  .card h2 {
    margin: 0 0 10px; font-size: 15px; color: var(--navy);
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid #edf2f7; padding-bottom: 8px;
  }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #edf2f7; }
  th { color: var(--muted); font-weight: 600; background: #f8fafc; }
  code { background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 11.5px; }
  .ctrl-panel { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
  .ctrl-panel input { width: 82px; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 6px; font-weight: 700; }
  .toast {
    margin-top: 8px; padding: 8px 12px; border-radius: 6px; font-size: 12.5px; display: none;
  }
  .toast.ok { display: block; background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .toast.err { display: block; background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
  .log-box {
    background: #0f172a; color: #e2e8f0; font-family: Consolas, monospace; font-size: 11.5px;
    padding: 10px 12px; border-radius: 6px; height: 220px; overflow-y: auto; line-height: 1.5;
  }
  .raw-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
  .raw-card { background: #f8fafc; border: 1px solid var(--border); border-radius: 6px; padding: 10px; font-size: 12px; }
  .raw-card pre { margin: 6px 0 0; white-space: pre-wrap; word-break: break-all; font-size: 11px; color: #334155; }
  @media (max-width: 1000px) {
    .kpi-row, .grid-2, .grid-eq, .raw-grid { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<header>
  <div>
    <h1>TECO × NTU DCIM MVP — Live Multi-Protocol Platform Demo</h1>
    <div class="sub">Modbus TCP (:15020) · BACnet/IP (:14788) · SNMPv2c + Trap (:11610/11620) · MQTT 3.1.1 (:11883) · Syslog RFC5424 (:15140) · REST API (:8080)</div>
  </div>
  <div class="header-right">
    <div class="role-box">
      <span>RBAC Role:</span>
      <select id="roleSelect">
        <option value="operator" selected>Operator (Monitor + Cooling Ctrl)</option>
        <option value="viewer">Viewer (Read-Only)</option>
      </select>
    </div>
    <span id="clockBadge" style="font-family:Consolas,monospace;font-size:12px;color:#93c5fd;">--:--:--</span>
  </div>
</header>

<main>
  <!-- Interactive Demo Trigger Bar -->
  <div class="demo-bar">
    <strong>Live Demo Triggers:</strong>
    <button class="btn-warn" onclick="triggerFault('ups_trap')">1. Fire SNMP Overload Trap + Syslog</button>
    <button class="btn-warn" id="btnOffline" onclick="triggerFault('toggle_pm2120_offline')">2. Disconnect PM2120 (Stale → Comm Error)</button>
    <button class="btn-warn" id="btnThermal" onclick="triggerFault('thermal_spike')">3. Inject CDU Thermal Spike (+5.5°C)</button>
    <button class="btn-danger" onclick="testPowerWrite()">4. Test Power Write (Red Line #1)</button>
    <button class="btn-ghost" onclick="triggerFault('reset_all')">Reset All</button>
  </div>

  <!-- Top KPI Cards -->
  <div class="kpi-row">
    <div class="kpi">
      <div class="label"><span>PM2120 Active Power (RO)</span><span class="pill p-modbus">Modbus TCP</span></div>
      <div class="val" id="kpiPower">-- kW</div>
      <div class="meta" id="kpiPowerMeta">Voltage: -- V · Current: -- A</div>
    </div>
    <div class="kpi">
      <div class="label"><span>UPS Output Load (RO)</span><span class="pill p-snmp">SNMPv2c</span></div>
      <div class="val" id="kpiUps">-- %</div>
      <div class="meta" id="kpiUpsMeta">Battery: -- % · Status: --</div>
    </div>
    <div class="kpi">
      <div class="label"><span>CDU Supply / Return Temp</span><span class="pill p-bacnet">BACnet/IP</span></div>
      <div class="val" id="kpiCdu">-- °C</div>
      <div class="meta" id="kpiCduMeta">Flow: -- L/min · Dew Point: -- °C</div>
    </div>
    <div class="kpi">
      <div class="label"><span>Cooling Strategy Control</span><span class="pill p-mqtt">MQTT 3.1.1</span></div>
      <div class="val" id="kpiSetpoint">-- °C</div>
      <div class="meta">Via Container Controller (ASHRAE TC 9.9 Interlock)</div>
    </div>
  </div>

  <!-- Canonical Data Model + Cooling Command Closed-Loop -->
  <div class="grid-2">
    <div class="card">
      <h2>
        <span>WS2 Canonical Data Model (Normalized Telemetry)</span>
        <span style="font-size:11.5px;color:var(--muted);">Unified ID · Unit · Access · Data Quality</span>
      </h2>
      <table>
        <thead>
          <tr><th>Point ID</th><th>Protocol</th><th>Raw Source</th><th>Value</th><th>Access</th><th>Quality</th></tr>
        </thead>
        <tbody id="pointsBody"></tbody>
      </table>
    </div>

    <div class="card">
      <h2>
        <span>WS4 Cooling Command &amp; Feedback Loop (MQTT)</span>
        <span class="pill p-mqtt">Red Line #2: Via Controller</span>
      </h2>
      <div class="ctrl-panel">
        <label for="tempInput"><strong>CDU Setpoint (°C):</strong></label>
        <input id="tempInput" type="number" step="0.5" value="18.0">
        <button class="btn-primary" onclick="sendCoolingCmd()">Send Safe Cmd</button>
        <button class="btn-danger" onclick="sendCoolingCmd(10.0)">Test Unsafe 10°C (&lt; Dew Point)</button>
      </div>
      <div id="cmdToast" class="toast"></div>
      <table>
        <thead>
          <tr><th>Cmd ID</th><th>Target</th><th>Status</th><th>Actual</th><th>Controller Reason</th></tr>
        </thead>
        <tbody id="cmdBody"></tbody>
      </table>
    </div>
  </div>

  <!-- Raw Heterogeneous Protocol Snapshots -->
  <div class="card" style="margin-bottom:16px;">
    <h2>
      <span>Raw Heterogeneous Protocol Wire Snapshots (Before WS2 Normalization)</span>
      <span style="font-size:11.5px;color:var(--muted);">Why DCIM needs a Canonical Data Model</span>
    </h2>
    <div class="raw-grid" id="rawGrid"></div>
  </div>

  <!-- Alerts (Native vs Platform) + Live Wire Protocol Log + Audit -->
  <div class="grid-eq">
    <div class="card">
      <h2>
        <span>Alerts &amp; Events (Native Device vs Platform Anomaly)</span>
        <span class="pill p-syslog">SNMP Trap + Syslog + WS2</span>
      </h2>
      <table>
        <thead>
          <tr><th>Time</th><th>Source Type</th><th>Protocol</th><th>Detail</th></tr>
        </thead>
        <tbody id="eventsBody"></tbody>
      </table>
    </div>

    <div class="card">
      <h2>
        <span>Live Wire-Level Protocol Stream &amp; RBAC Audit</span>
        <span style="font-size:11.5px;color:var(--muted);">Real Localhost TCP/UDP Traffic</span>
      </h2>
      <div class="log-box" id="logBox"></div>
      <h2 style="margin-top:12px;font-size:13.5px;">RBAC Audit Log</h2>
      <table>
        <thead><tr><th>Time</th><th>Role</th><th>Action</th><th>Result</th></tr></thead>
        <tbody id="auditBody"></tbody>
      </table>
    </div>
  </div>
</main>

<script>
function protoPill(p) {
  const k = p.toLowerCase();
  if (k.includes('modbus')) return `<span class="pill p-modbus">${p}</span>`;
  if (k.includes('bacnet')) return `<span class="pill p-bacnet">${p}</span>`;
  if (k.includes('snmp'))   return `<span class="pill p-snmp">${p}</span>`;
  if (k.includes('mqtt'))   return `<span class="pill p-mqtt">${p}</span>`;
  if (k.includes('syslog')) return `<span class="pill p-syslog">${p}</span>`;
  return `<span class="pill p-derived">${p}</span>`;
}
function qualPill(q) {
  if (q === 'Normal') return `<span class="pill q-normal">Normal</span>`;
  if (q === 'Stale')  return `<span class="pill q-stale">Stale</span>`;
  return `<span class="pill q-error">${q}</span>`;
}
function stPill(s) {
  return `<span class="pill st-${s.toLowerCase()}">${s}</span>`;
}
function showToast(msg, isErr) {
  const el = document.getElementById('cmdToast');
  el.textContent = msg;
  el.className = 'toast ' + (isErr ? 'err' : 'ok');
}

async function sendCoolingCmd(overrideTemp) {
  const role = document.getElementById('roleSelect').value;
  const val = overrideTemp !== undefined ? overrideTemp : parseFloat(document.getElementById('tempInput').value);
  const res = await fetch('/api/cooling/command', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Role': role},
    body: JSON.stringify({target_temp_c: val})
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.error || 'Command rejected', true);
  } else {
    showToast(`Command ${data.command.command_id} sent (${val}°C) via MQTT -> Container Controller`, false);
  }
  refresh();
}

async function testPowerWrite() {
  const role = document.getElementById('roleSelect').value;
  const res = await fetch('/api/power/command', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Role': role},
    body: JSON.stringify({action: 'trip_breaker'})
  });
  const data = await res.json();
  showToast(data.error, true);
  refresh();
}

async function triggerFault(action) {
  const res = await fetch('/api/demo/fault', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action})
  });
  const data = await res.json();
  showToast(data.message, false);
  refresh();
}

async function refresh() {
  try {
    const res = await fetch('/api/overview');
    const d = await res.json();
    document.getElementById('clockBadge').textContent = 'LIVE ' + d.local_time;

    const pm = {};
    for (const p of d.points) pm[p.point_id] = p;

    if (pm['power.pm2120.active_power']) {
      document.getElementById('kpiPower').textContent = pm['power.pm2120.active_power'].value + ' kW';
      document.getElementById('kpiPowerMeta').textContent =
        `Voltage: ${pm['power.pm2120.voltage_ln']?.value} V · Current: ${pm['power.pm2120.current_avg']?.value} A · Quality: ${pm['power.pm2120.active_power'].quality}`;
    }
    if (pm['power.ups.output_load']) {
      document.getElementById('kpiUps').textContent = pm['power.ups.output_load'].value + ' %';
      document.getElementById('kpiUpsMeta').textContent =
        `Battery: ${pm['power.ups.battery_charge']?.value}% · Status: ${pm['power.ups.battery_status']?.value}`;
    }
    if (pm['cooling.cdu.supply_temp']) {
      document.getElementById('kpiCdu').textContent =
        `${pm['cooling.cdu.supply_temp'].value} / ${pm['cooling.cdu.return_temp']?.value} °C`;
      document.getElementById('kpiCduMeta').textContent =
        `Flow: ${pm['cooling.cdu.flow_rate']?.value} L/min · Dew Point: ${pm['cooling.env.dew_point']?.value} °C`;
    }
    if (pm['cooling.cdu.setpoint_temp']) {
      document.getElementById('kpiSetpoint').textContent = pm['cooling.cdu.setpoint_temp'].value + ' °C';
    }

    // Button labels
    document.getElementById('btnOffline').textContent = d.sim_flags.pm2120_online
      ? '2. Disconnect PM2120 (Stale → Comm Error)'
      : '2. Reconnect PM2120 (Restore Online)';
    document.getElementById('btnThermal').textContent = d.sim_flags.thermal_fault
      ? '3. Clear CDU Thermal Spike'
      : '3. Inject CDU Thermal Spike (+5.5°C)';

    // Canonical table
    document.getElementById('pointsBody').innerHTML = d.points.map(p => `
      <tr>
        <td><code>${p.point_id}</code></td>
        <td>${protoPill(p.protocol)}</td>
        <td style="color:#475569;">${p.raw_source}</td>
        <td><strong>${p.value}</strong> ${p.unit}</td>
        <td><code>${p.access}</code></td>
        <td>${qualPill(p.quality)}</td>
      </tr>`).join('');

    // Commands table
    document.getElementById('cmdBody').innerHTML = d.commands.length === 0
      ? '<tr><td colspan="5" style="color:#64748b;">No cooling commands sent yet. Try sending 18.0°C (Safe) or 10.0°C (Unsafe)!</td></tr>'
      : d.commands.slice(0, 8).map(c => `
        <tr>
          <td><code>${c.command_id}</code></td>
          <td>${c.target_temp_c} °C</td>
          <td>${stPill(c.status)}</td>
          <td>${c.actual_temp_c !== null ? c.actual_temp_c + ' °C' : '-'}</td>
          <td style="font-size:11.5px;">${c.reason}</td>
        </tr>`).join('');

    // Raw snapshots
    const rs = d.raw_snapshots || {};
    const cards = [];
    if (rs.modbus) {
      cards.push(`<div class="raw-card">${protoPill('Modbus TCP')} <strong>${rs.modbus.endpoint}</strong>
        <pre>Registers[3000..3007]: ${JSON.stringify(rs.modbus.raw_registers)}
Req Hex: ${rs.modbus.req_hex}
${rs.modbus.note}</pre></div>`);
    }
    if (rs.bacnet) {
      cards.push(`<div class="raw-card">${protoPill('BACnet/IP')} <strong>${rs.bacnet.endpoint}</strong>
        <pre>${(rs.bacnet.objects || []).map(o => `${o.obj} => ${o.value} ${o.unit} [${o.status}]`).join('\n')}
${rs.bacnet.note}</pre></div>`);
    }
    if (rs.snmp) {
      cards.push(`<div class="raw-card">${protoPill('SNMPv2c')} <strong>${rs.snmp.endpoint}</strong>
        <pre>${Object.entries(rs.snmp.varbinds || {}).map(([k,v]) => `${k} = ${v}`).join('\n')}
${rs.snmp.note}</pre></div>`);
    }
    document.getElementById('rawGrid').innerHTML = cards.join('');

    // Events
    document.getElementById('eventsBody').innerHTML = d.events.slice(0, 10).map(e => `
      <tr>
        <td><code>${e.local_time}</code></td>
        <td><strong>${e.source_type}</strong></td>
        <td>${protoPill(e.protocol)}</td>
        <td>${e.message}</td>
      </tr>`).join('');

    // Logs
    document.getElementById('logBox').innerHTML = d.logs.slice(0, 25).map(l =>
      `<div><span style="color:#94a3b8;">[${l.time}]</span> <span style="color:#38bdf8;font-weight:700;">[${l.protocol}]</span> ${l.message}</div>`
    ).join('');

    // Audit
    document.getElementById('auditBody').innerHTML = d.audit_log.slice(0, 6).map(a => `
      <tr>
        <td><code>${a.time}</code></td>
        <td><code>${a.role}</code></td>
        <td>${a.action}</td>
        <td><strong>${a.result}</strong></td>
      </tr>`).join('');
  } catch (err) {
    console.error(err);
  }
}

refresh();
setInterval(refresh, 1500);
</script>
</body>
</html>
"""


def start_web_server(platform: TECO_DCIM_Platform, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Suppress noisy default HTTP access logs so terminal focuses on OT protocols
            pass

        def _send_json(self, status: int, obj: dict):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/overview":
                self._send_json(200, platform.get_snapshot())
            else:
                self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = {}
            role = self.headers.get("X-Role", "viewer").lower()

            if path == "/api/cooling/command":
                res = platform.send_cooling_command(role, float(body.get("target_temp_c", 20.0)))
                self._send_json(res.get("http_status", 200), res)
            elif path == "/api/power/command":
                res = platform.attempt_power_command(role)
                self._send_json(res.get("http_status", 403), res)
            elif path == "/api/demo/fault":
                res = platform.trigger_demo_action(str(body.get("action", "")))
                self._send_json(200 if res.get("ok") else 400, res)
            else:
                self._send_json(404, {"error": "Not found"})

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True, name="REST-WebServer").start()
    platform.log("REST", f"Northbound REST API & Web Dashboard running at http://{host}:{port}")
    return server
