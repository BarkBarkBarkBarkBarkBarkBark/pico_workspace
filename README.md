# pico_workspace

This repo contains MicroPython experiments + a deployable Pico project layout.

## Repo Layout

- `human_context/`                #
  - `useful_pdf_documents.pdf`    #
- `machine_code/`                 #
  - `ingested/`                   #
  - `prompts/`                    #
  - `DEV_GUIDELINES.md`           #
  - `useful_documentations.yaml`  #
- `pico/`                         #
  - `app/`                        #
  - `lib/`                        #
  - `boot.py`                     #
  - `main.py`                     #
- `test_functions/`               #
- `tools/`                        #
- `README.md`                     #
- `requirements.txt`              #




## Recommended layout

- `pico/` — **what gets copied to the Pico filesystem**
  - `main.py` — device entrypoint
  - `boot.py` — optional early-boot config
  - `app/` — your application modules (Wi-Fi, hardware, services)
  - `lib/` — optional third-party libraries (e.g. MQTT client)
- `tools/` — host-side helpers (deploy, etc.)
- `machine_context/` — hardware inventory + pin references

## Wi-Fi

1. On your computer, copy:
   - `pico/app/secrets_example.py` → `pico/app/secrets.py`
2. Edit `pico/app/secrets.py` and set `WIFI_SSID` / `WIFI_PASSWORD`.

`pico/app/wifi.py` exposes:
- `ensure_connected()`
- `connect(ssid, password)`
- `ip_address()`

## Deploy to the Pico

Option A: mpremote (portable)

- Install: `pip install mpremote`
- Deploy: `python tools/deploy_mpremote.py`
- If needed: `python tools/deploy_mpremote.py --port /dev/tty.usbmodemXXXX`

Option B: MicroPico extension

If you use the VS Code MicroPico extension:

- Upload **the contents of** `pico/` to the Pico device root, so the Pico ends up with:
  - `/main.py`
  - `/boot.py`
  - `/app/...`
- Easiest path: open the `pico/` folder as the MicroPico “project” (there is a `pico/.micropico` marker).

If you see `ImportError: no module named 'app'`, it usually means you uploaded the repo root and the Pico now has `/pico/app/...` instead of `/app/...`.

## I2S Mic FFT Spectrogram (single-file)

This repo includes a single-file MicroPython app that:
- reads an INMP441 I2S mic,
- computes an onboard FFT,
- serves a live spectrum + spectrogram web UI.

File:
- `mic_light.py`

### Wiring (Pico 2 W → INMP441)

Power:
- Pico `3V3(OUT)` → INMP441 `VDD`
- Pico `GND` → INMP441 `GND`
- Do **not** power the INMP441 from 5V.

I2S:
- Pico `GP10` (BCLK/SCK) → INMP441 `SCK`
- Pico `GP11` (WS/LRCLK) → INMP441 `WS`
- Pico `GP12` (SD in) → INMP441 `SD`

Channel select:
- Set INMP441 `L/R` to the **Left** slot (often `GND` = Left). This script uses `I2S.MONO` (Left).

Breadboard power:
- Easiest is to power the Pico via USB, then use Pico `3V3(OUT)` + `GND` to feed the breadboard rails.

### WiFi secrets

Create `secrets.py` on the Pico device root:

```py
WIFI_SSID = "your-ssid"
WIFI_PASSWORD = "your-password"
```

### Deploy / run

MicroPython runs `/main.py` at boot. Copy `mic_light.py` to the Pico root as `main.py`:

```bash
mpremote fs cp mic_light.py :main.py
mpremote fs cp secrets.py :secrets.py
mpremote reset
```

Then open:
- `http://<pico_ip>:8080/`
- `http://<pico_ip>:8080/fft`
- `http://<pico_ip>:8080/meta`
