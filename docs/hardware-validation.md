# Hardware validation

Real-device claims require an entry here. Simulator results are listed separately and **prove nothing about the hardware**.

## Environment
| Item | Value |
|---|---|
| Amplifier model / Mk II? | CXA81, **original (Mk I)**, per the owner (2026-11-28) |
| Firmware (14,02 reply) | `04000G01A61E` (observed 2026-11-28) |
| Protocol version (14,01 reply) | `1.1` (observed 2026-11-28; the PDF's example is `1.0`) |
| Bridge model / firmware | USR-W610 / _not recorded_ |
| Bridge settings | STA mode, transparent, TCP server, RS232 9600 8N1, no flow control, registration/heartbeat packets off, TCP password off |
| Cable / adapter used | DB9 **male-to-female** cable, per the owner. Its internal wiring was not measured; it worked, so TX and RX are crossed correctly between the two devices |
| HA version / install type | 2026.11.2 (from mDNS, 2026-11-25) / Container on Synology |

## Checklist
| # | Question | Evidence needed | Result |
|---|---|---|---|
| H1 | Cable and pinout work (TX↔RX, GND) | probe exit 0 | **Pass** (2026-11-28, run B). Both directions work. |
| H2 | Which request group format is accepted (`#1,01` vs `#01,01`)? | probe `--group-format both` | **Both** are answered identically, on and in standby (runs B, C). |
| H3 | Exact reply formatting (padding, CR vs CRLF from the bridge) | probe hex dump | Replies and errors use **two-digit groups**, end in **CR only** (`0d`, no LF). Source codes are two digits. Several frames can arrive in one TCP read (run C). |
| H4 | Does the bridge inject bytes on connect? | probe OPEN window | **None seen** in the 0.5 s before the first request, or anywhere else, with registration and heartbeat packets off. |
| H5 | Answers to power, mute and source queries **in standby** | probe with amp in standby | Power: `#02,01,0`. Mute and source: error **`#00,04`** (can't be actioned now). Protocol and firmware version queries are still answered (run C). |
| H6 | Setter replies: is the 02,01/02,03/04,01 frame sent? Once or twice? | `--allow-writes` runs | **Yes, once.** Every setter is answered by exactly one matching state reply with the new value (runs D, E). |
| H7 | Wake-up time from standby until the power reply | probe timing | Power-on command: reply after **3.0 s**, sent together with source and mute (`#02,01,1` `#04,01,00` `#02,03,0`). Standby command: reply after **1.2 s**. A read-only run started a few seconds after the wake reply got normal answers for power, mute and source (run E). |
| H8 | Unsolicited pushes from the remote and front panel; latency (target < 2 s in HA) | probe `--listen` | **Pushes work** for mute, source and power from the IR remote (runs B, C). A remote power-on pushes power, source and mute together. Front panel and end-to-end latency in HA: not yet measured. |
| H9 | A1 Balanced reported as `20` and distinct from A1 `00` | probe | **Pass** (2026-11-28, from HA). Selecting A1 Balanced (`#3,04,20`) and then A1 (`#3,04,00`) were each confirmed. The client accepts a setter only when the reply carries the requested code, so the amplifier answered `20` and `00` respectively. No raw transcript was taken for this step. |
| H10 | Source codes on a Mk II, if applicable | probe | **Not applicable**: this unit is the original CXA81. Codes `00` A1, `01` A2, `04` D1, `14` Bluetooth matched the owner's button presses in order (run B). |
| H11 | Wi-Fi interruption → unavailable → automatic recovery | HA on Synology: entity state history | **Covered by H12 and simulation; not tested separately** (owner decision, 2026-11-28). To HA a Wi-Fi drop looks like the power cycle in H12: the connection goes silent, the liveness poll fails, the entities go unavailable, and the client reconnects. One difference is untested: the bridge keeps running, so it may hold the old TCP connection open for a while, and there are briefly two connections when HA reconnects. The mock's half-open-link and second-client tests cover our side of that. |
| H12 | Bridge power cycle and HA restart recovery | HA on Synology | **Pass** (2026-11-28). Power cycle, times from the HA activity log: bridge unplugged 14:08:32; all three entities unavailable at 14:10:02 (90 s, within the expected 60–120 s of two failed polls); bridge back on the network 14:10:58; entities back at 14:11:10 (12 s) with the correct state (on, muted, A2). No command was replayed; the amplifier was unchanged. HA restarts: seen twice the same day (install and update); the entities came back with the correct state each time without intervention. |
| H13 | Behaviour with a second TCP client connected | probe in two terminals | **Not tested on hardware: single client by design** (owner decision, 2026-11-28; no second client is planned). How the W610 shares replies between clients is unknown. Our side is covered in simulation: with every reply forwarded to every client, another client's queries and writes keep the state correct, and a foreign reply during our setter raises `CXANotConfirmedError` instead of a false success (`test_client.py`). |
| H14 | Setup from the HA UI on the real install: read-only test passes, no state change on the amplifier | HA on Synology + probe transcript | **Pass** (2026-11-28, HA 2026.11.2 Container on Synology). Setup succeeded; the device shows firmware `04000G01A61E`. No probe transcript was taken during setup, so "no state change" rests on the code and tests. |
| H15 | Power, mute and source commands from HA are confirmed; front-panel changes appear in HA (latency) | HA on Synology | **Pass, except latency not measured** (2026-11-28, after PR #9 was installed). From the device page: mute off, mute on, source D1, source A2; each was confirmed in HA within about a second with no error, and logged in the activity log. HA shows a change only after the amplifier's confirming reply, so the state is the amplifier's own; the owner did not separately report what the amplifier's display showed. Remote changes: power on/off appeared in the activity log; source and mute changes appeared in the entity state (`source: A2`, `is_volume_muted: true`). Power commands from HA were not repeated after PR #9 (power was tested from the probe, run E). The source select and mute switch show the current values on the device page, which the media player dialog did not (no mute button without volume, no current source). |
| H16 | The HA container can reach the bridge (Docker networking on Synology) | HA setup succeeds | **Pass** (2026-11-28). |

## Probe sessions (2026-11-28)
All runs used `tools/probe.py` from a Mac on the same LAN. The bridge address is left out on purpose. JSONL transcripts are kept locally and are git-ignored.

| Run | Conditions | Result |
|---|---|---|
| A | Amp on, `--group-format both --listen 30` | Exit 1. Every query unanswered. Remote presses produced bursts of only `00` and `e0` bytes, about 25 bytes per message. **Cause: the bridge's serial settings were wrong** (the owner found and corrected them). This byte pattern is a useful sign of a baud-rate mismatch. |
| B | Amp on, same command, after fixing the bridge | Exit 0. Power `1`, mute `0`, source `04` (D1), protocol `1.1`, firmware `04000G01A61E`. Reply time about 60–120 ms. During the listen window: mute pushes `#02,03,1`/`#02,03,0` and source pushes `01`, `04`, `14`, `00`, matching the owner's presses (A2, D1, Bluetooth, A1). |
| C | Amp in standby, same command; owner pressed power on the remote after about 15 s | Exit 0. Power `0`; mute and source `#00,04`; version queries answered. On the remote power-on, one TCP read carried `#02,01,1\r#04,01,00\r#02,03,0\r`. |
| D | Amp on, `--allow-writes`: mute on, mute off, source D1, source A1 | All exit 0. `#1,04,1` → `#02,03,1`; `#1,04,0` → `#02,03,0`; `#3,04,04` → `#04,01,04`; `#3,04,00` → `#04,01,00`. Reply time 76–162 ms. |
| E | `--allow-writes`: standby, then on; then a read-only run | All exit 0. `#1,02,0` → `#02,01,0` after 1180 ms. `#1,02,1` → `#02,01,1`, `#04,01,00`, `#02,03,0` after 3014 ms. The read-only run right afterwards was answered normally. |

Writes used unpadded groups (the probe default). Padded writes were not tried.

## Home Assistant sessions (2026-11-28)
HA 2026.11.2, Container on Synology; bridge address left out on purpose.

| Step | Result |
|---|---|
| Install (main after PR #8) | Fresh HA backup first; folder copied with DSM File Station; HA restarted. Setup passed (H14, H16). Media player only. |
| Remote use | Power on/off logged in the activity log; source and mute visible only in the entity's attributes (`source: A2`, `is_volume_muted: true`). The media player dialog showed no mute button and no current source. |
| Update (main after PR #9) | Fresh backup first; files overwritten in place; HA restarted. Device page showed Mute (on) and Source (A2), matching the amplifier. |
| Commands from HA | Mute off → on, source D1 → A2: all confirmed, no errors, each logged in the activity log (H15). Amplifier left as found: on, muted, A2. |
| A1 Balanced (H9) | Source A1 Balanced, then A1, then back to A2: all confirmed, no errors. |
| Bridge power cycle (H12) | Unavailable 90 s after unplugging; recovered 12 s after the bridge rejoined the network; state correct, nothing replayed. |

## Serial port sessions (2026-12-06)
A second, contributor-owned CXA81 on a Home Assistant Connect AUX-2. It was first run with a version adapted for the serial port transport (the same protocol and client code over `SerialEndpoint`), then with this branch itself (last row). Evidence: the integration's diagnostics and Home Assistant's state history, read from the running instance.

| Item | Value |
|---|---|
| Amplifier | CXA81 (Mk I or Mk II not recorded) |
| Firmware (14,02 reply) | `03000G01A61E` (differs from the first unit's `04000G01A61E`) |
| Protocol version (14,01 reply) | `1.1` |
| Port | Connect AUX-2 "RS-232 Port 1" (ESPHome serial proxy, AUX-2 firmware 2026.9.0), selected in setup as `esphome-hass://esphome/<entry>?port_name=RS-232+Port+1` |
| Cable / TX/RX swap switch | Cable not recorded. The port's **RS-232 TX/RX Swap switch had to be flipped** from the position the AUX-2 shipped in before the amplifier answered, per the owner (2026-12-06). Nabu Casa's factory setting is X (crossover), so the working position is II (straight-through), assuming the switch was still at the factory setting. |
| HA version / install type | 2026.11.3 / Home Assistant OS 18.5 on a Raspberry Pi (aarch64) |

| Step | Result |
|---|---|
| Setup (read-only) | Passed; the device reports firmware and protocol version as above. |
| State changes, 2026-12-06 11:15–11:18 | Mute on then off, standby then on, source D1 then A1, all reflected in HA. Whether each change came from HA or from the remote was not recorded. |
| Link health after about 30 minutes | Connected, 0 reconnects, 0 malformed and 0 unknown frames, no last error. |
| Owner's summary | "it works well". |
| This branch on the hardware (12:30–12:40) | The branch was installed through the Marketplace (custom repository, branch `feat/serial-port-transport`). The adapted version was disabled so it would not compete for the port, and HA was restarted. **Setup:** chose **Serial port**, then picked AUX-2 RS-232 Port 1 from the selector; the entry loaded. **Diagnostics:** transport `serial`, port redacted, firmware `03000G01A61E`, protocol 1.1, 0 reconnects, 0 malformed frames. **Commands from HA, each confirmed by the amplifier:** mute on, then off; source D1 via the media player, then A1 via the select; standby, then on. The amplifier was left as found (on, A1, unmuted). |
| Review fixes on the hardware (b2af9fb, 2027-01-01 13:14–13:17, HA 2026.12.4) | Installed through the Marketplace, HA restarted; the entry loaded with 0 reconnects. Mute on, then off; source D1 via the media player, then A1 via the select; standby, then on: each confirmed by the amplifier. |
| AUX-2 restart (b2af9fb, same session) | Restarted with its ESPHome restart button. The link was lost at 13:16:41.4; two reconnect attempts failed while ESPHome was disconnected ("Not connected to …", which serialx raises as `SerialException`); reconnected at 13:16:47.9 (6.5 s) with the correct state (on, A1, unmuted). Nothing was replayed. Diagnostics: 1 reconnect, 0 malformed frames, no last error. The log showed the port without its query string. The previous version was not given the same test on hardware. |

Not tested on hardware: a local USB-to-RS232 adapter, and reconfiguring an existing bridge entry to a serial port.

## Simulator and validator results (not hardware evidence)
Latest: 2027-01-01, branch `feat/serial-port-transport`. Command: `uv run pytest -q`. Environment: Python 3.14.6, HA 2026.10.4 test harness, Linux. Result: **203 passed**.

| Suite | Tests | Covers |
|---|---|---|
| `test_protocol.py` | 83 | Byte-exact documented examples, malformed input, stream framing |
| `test_client.py` | 64 | Client against the mock over loopback TCP, including a second TCP client; the serial endpoint through serialx `socket://` and on a pty; no URL secret in logs or errors |
| `test_tools.py` | 8 | Probe is read-only by default, fixed listen window; mock error replies and observed standby mode |
| `test_config_flow.py`, `test_init.py`, `test_media_player.py`, `test_select_switch.py`, `test_diagnostics.py` | 48 | The integration inside HA's test harness, against the mock, for both transports |

Official validators (GitHub Actions): **hassfest passes**. **HACS action: all 10 checks pass** (first on PR #13, 2026-11-28, after the brand icon was added). It now runs on every PR.

A real, running HA instance with its UI: done on the owner's Synology on 2026-11-28 (H14–H16 above), with the media player only.

The mock simulates both group-format policies, four standby behaviours (one of them, `observed_cxa81`, copied from the real unit), delayed and slow-wake replies, 1-byte fragmentation, CRLF, coalesced and noisy frames, duplicate setter notifications, a silent amplifier behind a live TCP socket, abrupt disconnects, a bridge restart and a half-open link.

**Mock standby mode from hardware:** `observed_cxa81` reproduces runs C and E: power and version queries answered, mute and source commands rejected with `00,04`, and waking (by command or remote) sends power, source and mute together. It is used in `test_client.py`, `test_tools.py` and `test_select_switch.py`; the mock's default is still `queries_ok`, so the older tests keep their meaning.
