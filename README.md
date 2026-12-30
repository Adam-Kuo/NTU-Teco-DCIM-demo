# TECO × NTU DCIM MVP — Portable Live Multi-Protocol Demo

這是一套**零外部套件依賴（100% 純 Python 3 標準函式庫）、完全可離線執行**的本機多協定模擬與 Mini-DCIM Demo，換到任何一台裝有 Python 3.10+ 的筆電（Windows / macOS / Linux）都能直接跑起來！

## 內含真實本機 Socket 協定
| 協定 | 傳輸與埠號 | 模擬設備 / 角色 | 對應計畫書章節 |
|---|---|---|---|
| **Modbus TCP** | TCP `127.0.0.1:15020` | Schneider PM2120 智慧電表（純唯讀 FC `0x03`） | 2.1 / 2.2 / Red Line #1 |
| **BACnet/IP** | UDP `127.0.0.1:14788` | Vertiv CoolPhase CDU / Chiller（ASHRAE 135 物件與單位） | 2.1 / 2.2 |
| **SNMPv2c + Trap** | UDP `11610` / Trap `11620` | 機櫃 UPS 網管卡（UPS-MIB OID 輪詢 + 過載 Trap 推播） | 2.1 / 2.2 |
| **MQTT 3.1.1** | TCP `127.0.0.1:11883` | 內建 Broker + 虛擬貨櫃控制器（散熱命令與硬體安全連鎖） | 2.1 / 2.4 / Red Line #2 |
| **Syslog (RFC 5424)** | UDP `127.0.0.1:15140` | 設備與閘道器原生事件日誌收錄 | 2.1 / 2.2 |
| **HTTP REST API** | TCP `127.0.0.1:8080` | 北向 API、RBAC 權限控管、Audit Log 與離線 Web 儀表板 | 2.1 / 2.5 |

## 快速啟動（兩步驟）
1. **啟動主系統與 Web 儀表板**：
   - Windows 可直接雙擊 `START_DEMO.bat`，或在終端機執行：
     ```bash
     python run_demo.py
     ```
   - 瀏覽器會自動開啟 `http://127.0.0.1:8080`，同時終端機會即時印出彩色底層協定通訊 Log。

2. **現場展示 Part 1（異質協定原始資料檢視）**：
   - 開啟第二個終端機執行：
     ```bash
     python inspect_raw_protocols.py
     ```
   - 現場直接秀出 Modbus TCP 原始 16-bit 整數、BACnet/IP 自描述物件、SNMPv2c OID 樹，以及轉換後的 WS2 共通資料模型 JSON。

## 現場互動 Demo 腳本建議（5–8 分鐘）
1. **異質協定對照**：跑 `inspect_raw_protocols.py`，讓老師看到為什麼需要 WS2 Canonical Data Model。
2. **正常監測與資料正規化**：切到瀏覽器儀表板，對照上方的統一 Canonical Table 與下方的 Raw Protocol Wire Snapshots。
3. **散熱命令閉環（正常情境）**：Role 維持 `Operator`，點 `Send Safe Cmd`（18.0°C）→ 觀察狀態從 `Sent → Accepted → Completed`，且 BACnet 讀回的 CDU Supply Temp 實際下降。
4. **硬體安全連鎖（紅線 #2）**：點 `Test Unsafe 10°C (< Dew Point)` → 貨櫃控制器依 ASHRAE TC 9.9 防結露規則直接 `Rejected`，並透過 Syslog 記錄。
5. **異常與斷線品質標記**：
   - 點 `1. Fire SNMP Overload Trap + Syslog` → 觀察 Native Device Alert 瞬間跳出。
   - 點 `2. Disconnect PM2120` → 觀察 PM2120 的 Data Quality 從 `Normal → Stale → Comm Error`。
6. **電力唯讀紅線（紅線 #1）與 RBAC**：
   - 點 `4. Test Power Write` → 平台直接回傳 `403 Forbidden` 並寫入 Audit Log。
   - 右上角切換 Role 為 `Viewer` 再點 `Send Safe Cmd` → RBAC 攔截並記錄稽核。
