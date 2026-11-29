# MeshSense dashboard

**NOTE: Since I have no access to the LoRa nodes I could not test the migration of BLE onto this dashboard so please let me know if anything is broken so I can go back to fix it.**
Also, a tested and working BLE implementation is available here: [ADDLINK LATER], it is basically the minimum code needed to connect to a node as a gateway, obtain readings and plot them live.  
---

Desktop dashboard for the Heltec WiFi LoRa 32 V3 sensor nodes running the ADCUplink Meshtastic module
(SEN66 air quality, SHT31 temp/humidity, propane over Modbus). Replaces meshy.py + liveplot.py.

    pip install -r requirements.txt
    python run.py                 # live   (same as: python -m meshsense)
    python run.py --demo          # simulated nodes, no hardware

## Layout

Top bar: **Live** · **History** · **Settings**, a connection status chip (click it to open the connection page), and fullscreen.

- **Live**: Node view / Compare / Slideshow, node sidebar (collapsible, Ctrl+B), time range buttons.
- **History**: Year > Month > Day tree, plots, sortable tables, CSV export.
- **Settings**: Connection · Nodes · Display & alerts · Data & storage. Everything applies immediately.
  Shortcuts: Ctrl+1/2/3 live views, Ctrl+4 History, Ctrl+, Settings, F11 fullscreen (Esc exits).

## Bluetooth (same flow as meshy.py)

Settings > Connection > Bluetooth:

1. **Scan nearby** lists Meshtastic nodes with signal strength (tick "Show all" to see every BLE device).
2. Select your gateway (e.g. `Meshtastic_30f8`) or type its name / address (blank = the only node in range).
3. **Pair…** pairs through the OS (PIN shown on the node's screen, default 123456). Pairing in the OS settings works too.
   **Remove pairing** undoes it. Remove stale paired Meshtastic entries first.
4. **Connect.** The device is saved; next launch reconnects automatically (can be turned off).
   Close the Meshtastic phone app first: a node accepts only one BLE client and stops advertising while connected.

Under the hood this is exactly meshy.py: `BLEInterface(address=<name or MAC>)`, subscribe to `meshtastic.receive`,
keep `TEXT_MESSAGE_APP` JSON. Added on top:

- tries the saved address, then the saved name;
- **automatic reconnect** with back-off (3, 5, 10, 15, 30 s) when the link drops or a connect fails; "Retry now" skips the wait;
- **stall watchdog**: restarts the link if no packet of any kind arrives for N minutes (default 15, 0 = off);
- failed handshakes are always disconnected, so BlueZ is not left holding a half-open link;
- readable errors with what to try (not found, not paired, several matches, Bluetooth off, permissions...);
- link status panel: gateway name/hardware/power, last packet, packet counts by type, reconnects; activity log with the
  library's own messages (Copy button for bug reports).
  USB serial and Network (TCP) work the same way. Demo needs no hardware.

## Storage

Every reading is written to SQLite as it arrives, tagged with its node id (Settings > Data & storage shows the path).

- Reopen later: graphs resume from the last stored reading and the time the app wasn't running shows as an empty stretch.
  The app can only record while it is running.
- "Live views show today's readings only": older days stay in History.
- Keep readings forever (default) or 30/90/180/365 days.
- Import a `readings.csv` written by meshy.py, export a node to CSV.

## Nodes

Right-click a node card or Settings > Nodes: rename, notes, plot colour, hide/show, delete
(deletes its stored readings; a node that keeps transmitting reappears). Hidden nodes still raise red alarm alerts.

## Alerts

Propane warn/alarm (%LFL), sensor alarm/error words, stale nodes; beep on new alarms. Thresholds in Settings > Display & alerts.
Fullscreen (plots only) keeps the alert banner visible.

## Code map

`protocol.py` payloads/thresholds/CSV import · `ble.py` scan, pair/unpair, error explanations · `link.py` Meshtastic link
(reconnect, watchdog) + demo · `store.py` SQLite · `data.py` series + gap handling · `widgets.py` tiles/plots ·
`views.py` Compare/Slideshow/History · `connection.py` connection page · `settings.py` settings pages ·
`dialogs.py` node editor · `app.py` main window · `theme.py` styling.
