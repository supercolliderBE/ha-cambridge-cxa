# Cambridge Audio CXA (Local Serial Bridge) for Home Assistant

> **Status: 0.1.0, first stable release** (2026-11-28), after a short same-day beta. Tested on one original CXA81 only. Checked against a real CXA81 through a USR-W610 (2026-11-28): with the probe tool, status, push updates, and power, mute and source control all work; in Home Assistant (2026.11.2 on a Synology), setup works, the state follows the remote, and mute and source commands from HA are confirmed by the amplifier. After a bridge power cycle it went unavailable within 90 s and recovered by itself 12 s after the bridge came back.

This custom integration controls a Cambridge Audio **CXA81** (CXA61 is selectable but untested) over its RS232 port. The connection goes either through a transparent Wi-Fi/Ethernet-to-serial bridge such as the PUSR USR-W610, or through a serial port Home Assistant can reach: a USB-to-RS232 adapter, or an ESPHome serial proxy port such as one on a **Home Assistant Connect AUX-2**. Everything is local: no cloud, no phone app and no extra container.

## Project status
| Milestone | Status |
|---|---|
| 1. Protocol encoder/parser | Done |
| 2. Async client, simulator, hardware probe | Done |
| 3. Home Assistant setup screen and entities | Done |
| 4. Validation on a real CXA81 + USR-W610 | Done: probe, Home Assistant setup and control, and recovery after a bridge power cycle all pass ([checklist](docs/hardware-validation.md)) |
| 5. HACS release (beta, then stable) | Done: `0.1.0` (beta `0.1.0b1` before it) |
| 6. Serial port transport (USB adapter, ESPHome serial proxy) | Done: works on one CXA81 through a Connect AUX-2 ([checklist](docs/hardware-validation.md#serial-port-sessions-2026-12-06)) |

## Compatibility
| Component | Status |
|---|---|
| Home Assistant | Minimum **2026.11.0**, the release line the maintainer runs (2026.11.2). Automated tests still run against 2026.10.4, because no 2026.11 test harness has been released yet. Tested on hardware in HA 2026.11.2 (Container on Synology). |
| Install types | Any that allow custom integrations (Container, OS, Supervised, Core). No extra add-on or container needed. |
| Amplifiers | **CXA81: verified on two units**: firmware `04000G01A61E` through a USR-W610 (probe and Home Assistant), and firmware `03000G01A61E` through a Connect AUX-2 (Home Assistant); both report protocol 1.1. CXA61: selectable in setup, untested. Mk II: unknown. |
| Bridges | **PUSR USR-W610: works** (TCP server, transparent, 9600 8N1; see [hardware setup](docs/hardware-setup.md)). Any transparent TCP-server-to-RS232 bridge at 9600 8N1 should work in principle. |
| Serial ports | **Home Assistant Connect AUX-2 RS-232 port: works** (ESPHome serial proxy; see [hardware setup](docs/hardware-setup.md#serial-port-eg-connect-aux-2)). Any port in Home Assistant's serial port list (Settings → Connectivity → Serial) should work in principle; local USB adapters are untested. |

**Not supported, by design:** volume. Cambridge's serial protocol defines no volume commands, so this integration shows no volume slider and no fake volume state. Playback controls are not supported either.

## Installation

### With HACS (recommended)
1. In HACS (in Home Assistant 2026.11 it's built in as **Marketplace**), add `https://github.com/supercolliderBE/ha-cambridge-cxa` as a custom repository (Marketplace: **Add from link**; this asks you to connect GitHub once). Choose type **Integration** if asked.
2. Open **Cambridge Audio CXA (Local Serial Bridge)** and choose **Install**. (To also get beta versions, choose **Include pre-releases** in its menu (⋮) first.)
3. Restart Home Assistant, then add the integration as in step 4 below.

### Manually
1. Back up your Home Assistant configuration folder.
2. Copy `custom_components/cambridge_cxa_home/` from this repository into `<config>/custom_components/`.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**, search for **Cambridge Audio CXA**, and choose how the amplifier is connected: **Network bridge** (enter the bridge's IP address and TCP port) or **Serial port** (pick the port, e.g. an AUX-2 RS-232 port). The connection test only reads state; it never switches the amplifier on or changes anything.

To uninstall: delete the integration entry, remove the folder, and restart.

### What you get
One device per amplifier, with three entities:
- **Media player:** on, off (standby), or unavailable when the bridge or amplifier can't be reached. Power on/off, mute and source.
- **Source** (select): shows and changes the input (A1–A4, D1–D3, Bluetooth, USB Audio, A1 Balanced).
- **Mute** (switch): on means muted.

Source and mute have their own entities because Home Assistant's media player dialog doesn't show the current source, shows no mute button without a volume control, and its activity log records only on/off. In standby the amplifier doesn't report source or mute, so both show *unknown* until it wakes.
- **Updates** are pushed by the amplifier when you use the remote or front panel.
- If the bridge's IP changes, or you move the amplifier to another bridge or serial port, use **Reconfigure** on the integration; the device and entities stay the same.
- **Diagnostics** can be downloaded from the device page; the bridge address or serial port is redacted.

## Repository layout
| Path | Purpose |
|---|---|
| `custom_components/cambridge_cxa_home/protocol.py` | Framing, encoding and parsing (no HA dependency) |
| `custom_components/cambridge_cxa_home/client.py` | Async client with reconnect and state, over a TCP bridge or a serial port (no HA dependency) |
| `custom_components/cambridge_cxa_home/__init__.py` | Config entry setup, retry and unload |
| `custom_components/cambridge_cxa_home/config_flow.py` | Setup and reconfigure screens (read-only connection test) |
| `custom_components/cambridge_cxa_home/entity.py` | Shared base: device, availability, push updates, error messages |
| `custom_components/cambridge_cxa_home/media_player.py` | The amplifier entity |
| `custom_components/cambridge_cxa_home/select.py`, `switch.py` | Source select and mute switch |
| `custom_components/cambridge_cxa_home/diagnostics.py` | Diagnostics download (address or port redacted) |
| `tests/` | 189 tests: protocol, client, tools, and HA-level tests against the simulator |
| `tools/mock_amplifier.py` | Simulated amplifier for development and tests |
| `tools/probe.py` | Read-only hardware probe (Python 3.11+, stdlib only) |
| `custom_components/cambridge_cxa_home/brand/` | The integration's own icon (an original drawing, no third-party logos) |
| `tools/make_brand_icon.py` | Regenerates that icon (`uv run --with pillow ...`) |
| `docs/` | [Plan](docs/PLAN.md), [architecture](docs/architecture.md), [protocol evidence](docs/protocol-evidence.md), [hardware setup](docs/hardware-setup.md), [validation](docs/hardware-validation.md), [progress log](docs/progress-log.md) |

## Development
```sh
uv sync --group dev          # Python 3.14.2+, HA test harness, ruff
uv run pytest -q
uv run ruff check . && uv run ruff format --check .

# Try the client and probe without hardware:
uv run python tools/mock_amplifier.py --port 8899          # terminal 1
uv run python tools/probe.py 127.0.0.1 8899 --listen 20    # terminal 2
```

## Provenance and licence
This is an independent implementation, written from Cambridge Audio's published *CXA61 and CXA81 Serial Control Protocol* (AP36646/2) and the official Home Assistant documentation. It does not copy or adapt the existing community integration. That integration has no stated licence.

The code is MIT-licensed (see [LICENSE](LICENSE)). The licence covers only this project's original work. Cambridge's protocol PDF is not redistributed here; it is [linked](docs/protocol-evidence.md) instead.

Cambridge Audio, CXA61 and CXA81 are trademarks of their owner. This project is not affiliated with or endorsed by Cambridge Audio.
