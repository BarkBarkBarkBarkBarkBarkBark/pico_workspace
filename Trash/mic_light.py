"""
Pico 2 W + INMP441 I2S mic → FFT → HTTP spectrum/spectrogram (MVP)

Why this MVP version
- Uses socket.recv() to parse HTTP (more reliable on MicroPython than readline()).
- Runs audio capture/FFT in a background thread so the web server still responds
  even if I2S read blocks (e.g. wiring/clock issues).
Pico 2 W + INMP441 I2S mic → FFT → HTTP spectrogram (MVP)

This is a reduced, MicroPython-friendly version intended for MicroPico:
right click this file → "Run this file on Pico".

Why your previous version could show "Serving…" but not render
 - Some MicroPython socket objects don't support .readline(); using recv() is safer.
 - If I2S read blocks (wiring/clock issues), a single-thread loop won't service HTTP.

Wiring (Pico 2 W → INMP441)
 - 3V3(OUT) → VDD
 - GND      → GND
 - GP10     → SCK/BCLK
 - GP11     → WS/LRCLK  (RP2 requires WS = BCLK + 1)
 - GP12     → SD        (mic data out into Pico)
 - L/R (SEL): set to LEFT slot (often GND). MicroPython MONO reads LEFT.


Wiring (Pico 2 W → INMP441)
- 3V3(OUT) → VDD
- GND      → GND
- GP10     → SCK/BCLK
- GP11     → WS/LRCLK
- GP12     → SD (mic data out into Pico)
- L/R (SEL): set to LEFT slot (often GND). MicroPython MONO reads LEFT.

How to use with MicroPico
- Right click this file → "Run this file on Pico".
- Edit WIFI_SSID/WIFI_PASSWORD below.

"""

import time
import network
import socket

from array import array


# -------------------------
# Config
# -------------------------

WIFI_SSID = input("Wifi Network: ")
WIFI_PASSWORD = input("Wifi Password: ")
WIFI_CONNECT_TIMEOUT_S = 20

HTTP_PORT = 8080

PIN_I2S_BCLK = 10  # GP10
PIN_I2S_WS = 11    # GP11 (must be BCLK+1 on RP2)
PIN_I2S_SD = 12    # GP12
I2S_ID = 0

SAMPLE_RATE_HZ = 16_000
BITS_PER_SAMPLE = 32
FFT_SIZE = 256
HOP_SIZE = 128
OUTPUT_BINS = 64
SAMPLE_SHIFT_RIGHT = 8
I2S_IBUF_BYTES = 16 * 1024

UPDATE_RATE_HZ = 20
EPS = 1e-7


# -------------------------
# Global state (shared)
# -------------------------

latest_bins = array("f", [-120.0] * OUTPUT_BINS)
latest_ts_ms = 0
latest_peak_db = -120.0
audio_ok = False
audio_err = ""


# -------------------------
# WiFi
# -------------------------


def connect_wifi():
    sta = network.WLAN(network.STA_IF)
    sta.active(True)

    if not sta.isconnected():
        print("Connecting WiFi…")
        sta.connect(WIFI_SSID, WIFI_PASSWORD)

        t0 = time.time()
        while not sta.isconnected():
            if time.time() - t0 > WIFI_CONNECT_TIMEOUT_S:
                raise RuntimeError("WiFi connect timeout")
            time.sleep(0.2)

    ip = sta.ifconfig()[0]
    print("WiFi connected:", ip)
    return ip


# -------------------------
# DSP (small radix-2 FFT)
# -------------------------


def hann_window(n):
    import math

    w = array("f", [0.0] * n)
    if n <= 1:
        return w
    for i in range(n):
        w[i] = 0.5 - 0.5 * math.cos((2.0 * math.pi * i) / (n - 1))
    return w


class Radix2FFT:
    def __init__(self, n):
        if n & (n - 1) != 0:
            raise ValueError("FFT size must be power of 2")
        self.n = n
        self._bitrev = self._build_bitrev(n)
        self._twiddles = self._build_twiddles(n)
        self.re = array("f", [0.0] * n)
        self.im = array("f", [0.0] * n)

    @staticmethod
    def _build_bitrev(n):
        bits = 0
        while (1 << bits) < n:
            bits += 1
        br = array("H", [0] * n)
        for i in range(n):
            x = i
            r = 0
            for _ in range(bits):
                r = (r << 1) | (x & 1)
                x >>= 1
            br[i] = r
        return br

    @staticmethod
    def _build_twiddles(n):
        import math

        tw = []
        size = 2
        while size <= n:
            half = size // 2
            wr = array("f", [0.0] * half)
            wi = array("f", [0.0] * half)
            for j in range(half):
                a = -2.0 * math.pi * j / size
                wr[j] = math.cos(a)
                wi[j] = math.sin(a)
            tw.append((wr, wi))
            size *= 2
        return tw

    def fft_real_inplace(self, x):
        n = self.n
        br = self._bitrev
        re = self.re
        im = self.im

        for i in range(n):
            j = br[i]
            re[j] = x[i]
            im[j] = 0.0

        size = 2
        stage = 0
        while size <= n:
            half = size // 2
            wr, wi = self._twiddles[stage]
            for start in range(0, n, size):
                for j in range(half):
                    idx1 = start + j
                    idx2 = idx1 + half

                    r2 = re[idx2]
                    i2 = im[idx2]
                    tr = wr[j] * r2 - wi[j] * i2
                    ti = wr[j] * i2 + wi[j] * r2

                    ur = re[idx1]
                    ui = im[idx1]

                    re[idx1] = ur + tr
                    im[idx1] = ui + ti
                    re[idx2] = ur - tr
                    im[idx2] = ui - ti
            size *= 2
            stage += 1


class FFTStream:
    def __init__(self):
        self.window = hann_window(FFT_SIZE)
        self.fft = Radix2FFT(FFT_SIZE)
        self.ring = array("i", [0] * FFT_SIZE)
        self.ring_idx = 0
        self.frame = array("f", [0.0] * FFT_SIZE)
        self.last_update_ms = 0
        self.period_ms = int(1000 / max(1, UPDATE_RATE_HZ))

    def push_i32(self, hop_i32):
        idx = self.ring_idx
        sh = SAMPLE_SHIFT_RIGHT
        for i in range(HOP_SIZE):
            self.ring[idx] = hop_i32[i] >> sh
            idx += 1
            if idx >= FFT_SIZE:
                idx = 0
        self.ring_idx = idx

    def update_bins_if_due(self):
        global latest_bins, latest_ts_ms, latest_peak_db

        now = time.ticks_ms()
        if time.ticks_diff(now, self.last_update_ms) < self.period_ms:
            return
        self.last_update_ms = now

        # Copy ring→frame with window
        ridx = self.ring_idx
        ring = self.ring
        w = self.window
        frame = self.frame
        for i in range(FFT_SIZE):
            src = ridx + i
            if src >= FFT_SIZE:
                src -= FFT_SIZE
            frame[i] = float(ring[src]) * w[i]

        # FFT
        self.fft.fft_real_inplace(frame)
        re = self.fft.re
        im = self.fft.im

        import math

        half_n = FFT_SIZE // 2
        group = max(1, half_n // OUTPUT_BINS)

        out = latest_bins
        peak = -120.0
        k = 0
        for bi in range(OUTPUT_BINS):
            acc = 0.0
            for _ in range(group):
                if k >= half_n:
                    break
                r = re[k]
                ii = im[k]
                acc += math.sqrt(r * r + ii * ii)
                k += 1
            if group > 1:
                acc /= group
            db = 20.0 * math.log10(acc + EPS)
            out[bi] = db
            if db > peak:
                peak = db

        latest_peak_db = peak
        latest_ts_ms = now


# -------------------------
# I2S capture thread
# -------------------------


def _bytes_to_i32_le(buf, out_i32):
    # buf: bytearray length HOP_SIZE*4
    # out_i32: array('i') length HOP_SIZE
    j = 0
    for i in range(HOP_SIZE):
        b0 = buf[j]
        b1 = buf[j + 1]
        b2 = buf[j + 2]
        b3 = buf[j + 3]
        j += 4
        v = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
        if v & 0x80000000:
            v -= 0x100000000
        out_i32[i] = v


def audio_worker():
    global audio_ok, audio_err

    try:
        from machine import I2S, Pin

        if PIN_I2S_WS != PIN_I2S_BCLK + 1:
            raise ValueError("RP2 I2S requires WS=BCLK+1")

        i2s = I2S(
            I2S_ID,
            sck=Pin(PIN_I2S_BCLK),
            ws=Pin(PIN_I2S_WS),
            sd=Pin(PIN_I2S_SD),
            mode=I2S.RX,
            bits=BITS_PER_SAMPLE,
            format=I2S.MONO,
            rate=SAMPLE_RATE_HZ,
            ibuf=I2S_IBUF_BYTES,
        )

        hop_bytes = bytearray(HOP_SIZE * 4)
        hop_i32 = array("i", [0] * HOP_SIZE)
        stream = FFTStream()

        audio_ok = True
        audio_err = ""
        print("Audio worker started")

        while True:
            n = i2s.readinto(hop_bytes)
            if not n:
                continue
            _bytes_to_i32_le(hop_bytes, hop_i32)
            stream.push_i32(hop_i32)
            stream.update_bins_if_due()

    except Exception as exc:
        audio_ok = False
        audio_err = str(exc)
        print("Audio worker error:", exc)


# -------------------------
# Web
# -------------------------


HTML = """<!doctype html>
<html>
<head>
  <meta charset='utf-8'>
  <meta name='viewport' content='width=device-width, initial-scale=1'>
  <title>Pico FFT</title>
  <style>
    body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif; margin: 16px; }
    canvas { border: 1px solid #ddd; border-radius: 8px; }
    #status { white-space: pre; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; margin-bottom: 12px; }
  </style>
</head>
<body>
  <h1>Pico FFT</h1>
  <div id='status'>Loading…</div>
  <canvas id='spec' width='512' height='256'></canvas>

  <script>
    const statusEl = document.getElementById('status');
    const c = document.getElementById('spec');
    const ctx = c.getContext('2d');

    function clamp(x,a,b){ return Math.max(a, Math.min(b, x)); }
    function colorForDb(db){
      const t = clamp((db + 90) / 70, 0, 1);
      const r = Math.floor(255 * clamp((t - 0.60) / 0.40, 0, 1));
      const g = Math.floor(255 * clamp((t - 0.30) / 0.70, 0, 1));
      const b = Math.floor(255 * clamp(1.0 - (t - 0.85) / 0.15, 0, 1));
      return `rgb(${r},${g},${b})`;
    }

    function drawColumn(bins){
      ctx.drawImage(c, -1, 0);
      const n = bins.length;
      const rowH = c.height / n;
      for(let i=0;i<n;i++){
        const db = bins[n - 1 - i];
        ctx.fillStyle = colorForDb(db);
        ctx.fillRect(c.width - 1, i * rowH, 1, Math.ceil(rowH));
      }
    }

    async function tick(){
      try{
        const r = await fetch('/fft', { cache: 'no-store' });
        const j = await r.json();
        statusEl.textContent = `ts_ms: ${j.ts_ms}\npeak_db: ${j.peak_db.toFixed(1)}\naudio_ok: ${j.audio_ok}${j.audio_err ? "\n"+j.audio_err : ""}`;
        drawColumn(j.bins);
      }catch(e){
        statusEl.textContent = 'fetch /fft failed: ' + e;
      }
    }
    setInterval(tick, 100);
  </script>
</body>
</html>
"""


def http_send(cl, status, content_type, body_bytes):
    hdr = (
        "HTTP/1.0 " + status + "\r\n"
        "Content-Type: " + content_type + "\r\n"
        "Content-Length: " + str(len(body_bytes)) + "\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    )
    cl.send(hdr)
    cl.send(body_bytes)


def json_fft_payload():
    # minimal manual JSON to avoid allocations
    bins_s = ",".join("{:.1f}".format(b) for b in latest_bins)
    body = (
        "{"
        '"ts_ms":' + str(latest_ts_ms) + ","
        '"peak_db":' + ("{:.1f}".format(latest_peak_db)) + ","
        '"audio_ok":' + ("true" if audio_ok else "false") + ","
        '"audio_err":' + '"' + (audio_err.replace('"', "'")) + '"' + ","
        '"bins":[' + bins_s + "]"
        "}"
    )
    return body.encode("utf-8")


def serve(ip):
    addr = socket.getaddrinfo("0.0.0.0", HTTP_PORT)[0][-1]
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except Exception:
        pass
    s.bind(addr)
    s.listen(2)
    s.settimeout(0.5)

    print("Serving on http://{}:{}/".format(ip, HTTP_PORT))

    while True:
        try:
            cl, _ = s.accept()
        except OSError:
            continue

        try:
            cl.settimeout(1.0)
            data = cl.recv(1024)
            if not data:
                continue
            line = data.split(b"\r\n", 1)[0]
            parts = line.split()
            if len(parts) < 2:
                http_send(cl, "400 Bad Request", "text/plain", b"bad request")
                continue
            method = parts[0]
            path = parts[1]

            if method != b"GET":
                http_send(cl, "405 Method Not Allowed", "text/plain", b"method not allowed")
            elif path == b"/" or path.startswith(b"/?:") or path.startswith(b"/?"):
                http_send(cl, "200 OK", "text/html; charset=utf-8", HTML.encode("utf-8"))
            elif path == b"/fft":
                http_send(cl, "200 OK", "application/json; charset=utf-8", json_fft_payload())
            else:
                http_send(cl, "404 Not Found", "text/plain", b"not found")
        except Exception:
            try:
                http_send(cl, "500 Internal Server Error", "text/plain", b"error")
            except Exception:
                pass
        finally:
            try:
                cl.close()
            except Exception:
                pass


def main():
    ip = connect_wifi()

    # Start audio thread if possible.
    try:
        import _thread

        _thread.start_new_thread(audio_worker, ())
    except Exception as exc:
        global audio_ok, audio_err
        audio_ok = False
        audio_err = "no _thread: {}".format(exc)
        print("Audio disabled:", audio_err)

    serve(ip)


main()
"""mic_light.py — Pico 2 W + INMP441 I2S mic → FFT → web spectrogram

Goal
- Capture mono audio from an INMP441 I2S mic.
- Compute a repeated FFT on-device.
- Serve a tiny HTTP server:
  - GET /      → single-page UI (spectrum + scrolling spectrogram)
  - GET /fft   → latest FFT bins as JSON
  - GET /meta  → configuration as JSON

Wiring (Raspberry Pi Pico 2 W → INMP441)
- Power:
  - Pico 3V3(OUT) → INMP441 VDD
  - Pico GND      → INMP441 GND
  - IMPORTANT: INMP441 is 3.3V logic. Do NOT power it from 5V.

- I2S signals (default pins; change in CONFIG below):
  - Pico GP10 (I2S BCLK/SCK) → INMP441 SCK
  - Pico GP11 (I2S WS/LRCLK) → INMP441 WS
  - Pico GP12 (I2S SD in)    → INMP441 SD

- Channel select:
  - Many INMP441 breakouts have an L/R (SEL) pin.
  - This script uses I2S.MONO, which reads the LEFT channel.
  - Common breakout convention: L/R = GND → Left, 3V3 → Right.
    If you see near-silence, flip L/R.

Breadboard power note
- Easiest: power the Pico via USB.
- Then use Pico 3V3(OUT) and GND to feed the breadboard rails.
- Make sure everything shares a common ground.

Deploying to the Pico
- MicroPython executes /main.py at boot.
- This repo keeps deployable files under pico/, but you requested a single root file.
  So: copy/rename this file to the Pico device root as main.py.
  Example (mpremote):
    mpremote fs cp mic_light.py :main.py
    mpremote reset

Performance notes
- This implementation avoids per-loop allocations in the audio/DSP path.
- JSON serialization for /fft will allocate a small string each request.

"""

import time

try:
    import os
except Exception:
    os = None

try:
    import ujson as json
except Exception:  # pragma: no cover (CPython local edits)
    import json

import network
import socket

from array import array


# =========================================================
# CONFIG
# =========================================================

# WiFi credentials are loaded from secrets.py if present:
WIFI_SSID = "NoodleNetwork"
WIFI_PASSWORD = "HurricaneHarvy"
WIFI_CONNECT_TIMEOUT_S = 20

HTTP_PORT = 8080

# RP2 I2S note (important): ws pin must be sck + 1.
PIN_I2S_BCLK = 10  # GP10
PIN_I2S_WS = 11    # GP11
PIN_I2S_SD = 12    # GP12 (DIN to Pico)

I2S_ID = 0
SAMPLE_RATE_HZ = 16_000

BITS_PER_SAMPLE = 32
CHANNELS = 1

FFT_SIZE = 256
HOP_SIZE = 128
OUTPUT_BINS = 64

WINDOW = "hann"
UPDATE_RATE_HZ = 20

# INMP441 is typically 24-bit left-justified within 32-bit frames.
# Shifting right by 8 often produces friendlier magnitudes.
SAMPLE_SHIFT_RIGHT = 8

# Internal I2S buffer (DMA). Larger = more tolerance for compute/network.
# Must be a multiple of bytes-per-sample.
I2S_IBUF_BYTES = 16 * 1024

EPS = 1e-7


# =========================================================
# WiFi
# =========================================================


def _load_wifi_secrets():
    # Order of preference:
    # 1) secrets.py (MicroPython-friendly)
    # 2) .env file on filesystem (simple KEY=VALUE lines)
    # 3) environment variables (mainly for host-side runs)

    ssid = None
    password = None

    try:
        import secrets

        ssid = getattr(secrets, "WIFI_SSID", None)
        password = getattr(secrets, "WIFI_PASSWORD", None)
    except ImportError:
        pass

    if not ssid or not password:
        env = _read_dotenv_any()
        ssid = ssid or env.get("WIFI_SSID")
        password = password or env.get("WIFI_PASSWORD")

    if (not ssid or not password) and os is not None:
        try:
            ssid = ssid or os.getenv("WIFI_SSID")
            password = password or os.getenv("WIFI_PASSWORD")
        except Exception:
            pass

    if not ssid or not password:
        raise RuntimeError(
            "WiFi secrets missing. Provide secrets.py (recommended on Pico) or place a .env file on the Pico filesystem root with WIFI_SSID/WIFI_PASSWORD. "
            "Note: MicroPico 'Run this file on Pico' typically does NOT upload .env automatically (and may skip dotfiles), so upload/create secrets.py on the Pico instead."
        )
    return str(ssid), str(password)


def _read_dotenv_any():
    # Try a few common locations.
    # On RP2 MicroPython, current dir is typically the filesystem root.
    for path in (".env", "/.env", "env", "wifi.env"):
        env = _read_dotenv(path)
        if env:
            return env
    return {}


def _read_dotenv(path):
    # Minimal .env parser: KEY=VALUE, supports quoted values, ignores comments/blank lines.
    out = {}
    try:
        with open(path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if not k:
                    continue
                if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                    v = v[1:-1]
                out[k] = v
    except Exception:
        return {}
    return out


def connect_to_wifi(timeout_s=WIFI_CONNECT_TIMEOUT_S):
    ssid, password = _load_wifi_secrets()

    sta = network.WLAN(network.STA_IF)
    sta.active(True)

    if not sta.isconnected():
        print("Connecting WiFi…")
        sta.connect(ssid, password)

        t0 = time.time()
        while not sta.isconnected():
            if time.time() - t0 > timeout_s:
                raise RuntimeError("WiFi connect timeout")
            time.sleep(0.2)

    ip = sta.ifconfig()[0]
    print("WiFi connected:", ip)
    return ip


# =========================================================
# DSP: Hann window + in-place radix-2 FFT (real input)
# =========================================================


def _hann_window(n):
    # Returns array('f') of length n
    import math

    w = array("f", [0.0] * n)
    if n <= 1:
        return w
    for i in range(n):
        w[i] = 0.5 - 0.5 * math.cos((2.0 * math.pi * i) / (n - 1))
    return w


class Radix2FFT:
    def __init__(self, n):
        if n & (n - 1) != 0:
            raise ValueError("FFT size must be power of 2")
        self.n = n
        self._bitrev = self._build_bitrev(n)
        self._twiddles = self._build_twiddles(n)

        self.re = array("f", [0.0] * n)
        self.im = array("f", [0.0] * n)

    @staticmethod
    def _build_bitrev(n):
        bits = 0
        while (1 << bits) < n:
            bits += 1

        br = array("H", [0] * n)
        for i in range(n):
            x = i
            r = 0
            for _ in range(bits):
                r = (r << 1) | (x & 1)
                x >>= 1
            br[i] = r
        return br

    @staticmethod
    def _build_twiddles(n):
        import math

        tw = []  # per-stage twiddles
        size = 2
        while size <= n:
            half = size // 2
            wr = array("f", [0.0] * half)
            wi = array("f", [0.0] * half)
            for j in range(half):
                angle = -2.0 * math.pi * j / size
                wr[j] = math.cos(angle)
                wi[j] = math.sin(angle)
            tw.append((wr, wi))
            size *= 2
        return tw

    def fft_real_inplace(self, x):
        # x: array('f') length n
        n = self.n
        br = self._bitrev
        re = self.re
        im = self.im

        for i in range(n):
            j = br[i]
            re[j] = x[i]
            im[j] = 0.0

        size = 2
        stage = 0
        while size <= n:
            half = size // 2
            wr, wi = self._twiddles[stage]

            for start in range(0, n, size):
                for j in range(half):
                    idx1 = start + j
                    idx2 = idx1 + half

                    r2 = re[idx2]
                    i2 = im[idx2]

                    tr = wr[j] * r2 - wi[j] * i2
                    ti = wr[j] * i2 + wi[j] * r2

                    ur = re[idx1]
                    ui = im[idx1]

                    re[idx1] = ur + tr
                    im[idx1] = ui + ti
                    re[idx2] = ur - tr
                    im[idx2] = ui - ti

            size *= 2
            stage += 1


# =========================================================
# Audio + FFT state
# =========================================================


class FFTStreamer:
    def __init__(self):
        self.window = _hann_window(FFT_SIZE) if WINDOW == "hann" else array("f", [1.0] * FFT_SIZE)
        self.fft = Radix2FFT(FFT_SIZE)

        # Ring buffer of raw int samples
        self._ring = array("i", [0] * FFT_SIZE)
        self._ring_idx = 0

        # Hop read buffer (int32)
        self._hop = array("i", [0] * HOP_SIZE)

        # Windowed float frame buffer
        self._frame = array("f", [0.0] * FFT_SIZE)

        # Latest output bins (dB)
        self.latest_bins = array("f", [ -120.0 ] * OUTPUT_BINS)
        self.latest_ts_ms = 0
        self.latest_peak_db = -120.0

        self._last_update_ms = 0
        self._update_period_ms = int(1000 / max(1, UPDATE_RATE_HZ))

    def push_hop(self, hop):
        # Apply optional right-shift and write into ring buffer
        idx = self._ring_idx
        if SAMPLE_SHIFT_RIGHT > 0:
            sh = SAMPLE_SHIFT_RIGHT
            for i in range(HOP_SIZE):
                self._ring[idx] = hop[i] >> sh
                idx += 1
                if idx >= FFT_SIZE:
                    idx = 0
        else:
            for i in range(HOP_SIZE):
                self._ring[idx] = hop[i]
                idx += 1
                if idx >= FFT_SIZE:
                    idx = 0
        self._ring_idx = idx

    def update_if_due(self):
        now = time.ticks_ms()
        if time.ticks_diff(now, self._last_update_ms) < self._update_period_ms:
            return
        self._last_update_ms = now

        # Build time-ordered frame from ring and apply window
        ring = self._ring
        ridx = self._ring_idx
        w = self.window
        frame = self._frame

        for i in range(FFT_SIZE):
            src = ridx + i
            if src >= FFT_SIZE:
                src -= FFT_SIZE
            frame[i] = float(ring[src]) * w[i]

        # FFT in-place
        self.fft.fft_real_inplace(frame)
        re = self.fft.re
        im = self.fft.im

        # Magnitudes for bins [0..N/2)
        import math

        half_n = FFT_SIZE // 2
        group = max(1, half_n // OUTPUT_BINS)

        peak = -120.0
        out = self.latest_bins

        out_i = 0
        k = 0
        while out_i < OUTPUT_BINS:
            acc = 0.0
            for _ in range(group):
                r = re[k]
                ii = im[k]
                mag = math.sqrt(r * r + ii * ii)
                acc += mag
                k += 1
                if k >= half_n:
                    break
            if group > 1:
                acc /= group

            db = 20.0 * math.log10(acc + EPS)
            out[out_i] = db
            if db > peak:
                peak = db
            out_i += 1

        self.latest_peak_db = peak
        self.latest_ts_ms = now


# =========================================================
# I2S RX
# =========================================================


def init_i2s():
    from machine import I2S, Pin

    if PIN_I2S_WS != PIN_I2S_BCLK + 1:
        raise ValueError("On RP2, I2S ws pin must be sck+1 (e.g., GP10/GP11)")

    i2s = I2S(
        I2S_ID,
        sck=Pin(PIN_I2S_BCLK),
        ws=Pin(PIN_I2S_WS),
        sd=Pin(PIN_I2S_SD),
        mode=I2S.RX,
        bits=BITS_PER_SAMPLE,
        format=I2S.MONO,
        rate=SAMPLE_RATE_HZ,
        ibuf=I2S_IBUF_BYTES,
    )
    return i2s


# =========================================================
# Web server
# =========================================================


_HTML = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Pico I2S FFT Spectrogram</title>
  <style>
    body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif; margin: 16px; }
    .row { display: flex; gap: 16px; flex-wrap: wrap; }
    .card { border: 1px solid #ddd; border-radius: 8px; padding: 12px; }
    canvas { image-rendering: pixelated; }
    #status { white-space: pre; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  </style>
</head>
<body>
  <h1>Pico I2S FFT</h1>
  <div id="status" class="card">Loading…</div>

  <div class="row">
    <div class="card">
      <h2>Spectrum</h2>
      <canvas id="spectrum" width="512" height="160"></canvas>
    </div>
    <div class="card">
      <h2>Spectrogram</h2>
      <canvas id="spec" width="512" height="256"></canvas>
    </div>
  </div>

<script>
const statusEl = document.getElementById('status');
const spectrum = document.getElementById('spectrum');
const sctx = spectrum.getContext('2d');

const spec = document.getElementById('spec');
const pctx = spec.getContext('2d');

function clamp(x, a, b){ return Math.max(a, Math.min(b, x)); }

function colorForDb(db){
  // db is typically negative. Map [-90..-20] to [0..1]
  const t = clamp((db + 90) / 70, 0, 1);
  // simple gradient: black -> blue -> cyan -> yellow -> white
  const r = Math.floor(255 * clamp((t - 0.60) / 0.40, 0, 1));
  const g = Math.floor(255 * clamp((t - 0.30) / 0.70, 0, 1));
  const b = Math.floor(255 * clamp(1.0 - (t - 0.85) / 0.15, 0, 1));
  return `rgb(${r},${g},${b})`;
}

function drawSpectrum(bins){
  const w = spectrum.width;
  const h = spectrum.height;
  sctx.clearRect(0,0,w,h);

  const n = bins.length;
  const barW = w / n;
  for(let i=0;i<n;i++){
    const db = bins[i];
    const t = clamp((db + 90) / 70, 0, 1);
    const bh = t * (h - 10);
    sctx.fillStyle = '#333';
    sctx.fillRect(i*barW, h - bh, Math.max(1, barW - 1), bh);
  }
}

function drawSpectrogramColumn(bins){
  const w = spec.width;
  const h = spec.height;

  // scroll left by 1px
  pctx.drawImage(spec, -1, 0);

  // draw new column at right
  const n = bins.length;
  const rowH = h / n;
  for(let i=0;i<n;i++){
    const db = bins[n - 1 - i]; // low freqs at bottom
    pctx.fillStyle = colorForDb(db);
    pctx.fillRect(w - 1, i * rowH, 1, Math.ceil(rowH));
  }
}

async function tick(){
  try{
    const r = await fetch('/fft', { cache: 'no-store' });
    const j = await r.json();

    statusEl.textContent = `ts_ms: ${j.ts_ms}\npeak_db: ${j.peak_db.toFixed(1)}\nbins: ${j.bins.length}`;

    drawSpectrum(j.bins);
    drawSpectrogramColumn(j.bins);
  }catch(e){
    statusEl.textContent = 'Error fetching /fft: ' + e;
  }
}

setInterval(tick, 50);
</script>
</body>
</html>
"""


def _http_response(body, *, status="200 OK", content_type="text/html; charset=utf-8"):
    headers = (
        "HTTP/1.0 " + status + "\r\n"
        "Content-Type: " + content_type + "\r\n"
        "Content-Length: " + str(len(body)) + "\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    )
    return headers.encode("utf-8") + body


def _json_fft_payload(stream):
    # Manual JSON (slightly faster / less overhead than dumping nested Python objects)
    bins = stream.latest_bins
    # One decimal place is enough for display
    bins_s = ",".join("{:.1f}".format(b) for b in bins)
    body = (
        "{"
        '"ts_ms":' + str(stream.latest_ts_ms) + ","
        '"peak_db":' + ("{:.1f}".format(stream.latest_peak_db)) + ","
        '"bins":[' + bins_s + "]"
        "}"
    )
    return body.encode("utf-8")


def _json_meta_payload():
    body = json.dumps(
        {
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "fft_size": FFT_SIZE,
            "hop_size": HOP_SIZE,
            "output_bins": OUTPUT_BINS,
            "window": WINDOW,
            "nyquist_hz": SAMPLE_RATE_HZ // 2,
        }
    )
    return body.encode("utf-8")


def serve_http(ip, streamer):
    addr = socket.getaddrinfo("0.0.0.0", HTTP_PORT)[0][-1]
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except Exception:
        pass

    s.bind(addr)
    s.listen(2)

    # Non-blocking accept so audio capture continues
    try:
        s.setblocking(False)
    except Exception:
        s.settimeout(0.0)

    print("Serving on", "http://{}:{}/".format(ip, HTTP_PORT))

    while True:
        try:
            cl, _ = s.accept()
        except OSError:
            return  # should never happen here; server loop is managed externally
        except Exception:
            return
        else:
            try:
                # Read request line
                req = cl.readline()
                if not req:
                    cl.close()
                    continue

                # Consume headers
                while True:
                    line = cl.readline()
                    if not line or line == b"\r\n":
                        break

                try:
                    parts = req.decode("utf-8").split()
                    method = parts[0]
                    path = parts[1]
                except Exception:
                    method = "GET"
                    path = "/"

                if method != "GET":
                    cl.send(_http_response(b"Method not allowed", status="405 Method Not Allowed", content_type="text/plain"))
                elif path == "/" or path.startswith("/?"):
                    cl.send(_http_response(_HTML.encode("utf-8")))
                elif path == "/fft":
                    body = _json_fft_payload(streamer)
                    cl.send(_http_response(body, content_type="application/json; charset=utf-8"))
                elif path == "/meta":
                    body = _json_meta_payload()
                    cl.send(_http_response(body, content_type="application/json; charset=utf-8"))
                else:
                    cl.send(_http_response(b"Not found", status="404 Not Found", content_type="text/plain"))
            except Exception as exc:
                try:
                    cl.send(_http_response(("Error: {}".format(exc)).encode("utf-8"), status="500 Internal Server Error", content_type="text/plain"))
                except Exception:
                    pass
            finally:
                try:
                    cl.close()
                except Exception:
                    pass


# =========================================================
# Main
# =========================================================


def main():
    ip = connect_to_wifi()

    # I2S init (assumed available; if it fails you'll see a clear exception)
    i2s = init_i2s()

    streamer = FFTStreamer()

    # Bind server socket once, then run a combined loop.
    addr = socket.getaddrinfo("0.0.0.0", HTTP_PORT)[0][-1]
    srv = socket.socket()
    try:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except Exception:
        pass
    srv.bind(addr)
    srv.listen(2)
    try:
        srv.setblocking(False)
    except Exception:
        srv.settimeout(0.0)

    print("Serving on", "http://{}:{}/".format(ip, HTTP_PORT))

    while True:
        # 1) Read a hop of audio
        nbytes = i2s.readinto(streamer._hop)
        if not nbytes:
            continue

        # 2) Push into ring and update FFT at target rate
        streamer.push_hop(streamer._hop)
        streamer.update_if_due()

        # 3) Handle at most one HTTP request per loop iteration (non-blocking)
        try:
            cl, _ = srv.accept()
        except OSError:
            continue
        except Exception:
            continue

        try:
            req = cl.readline()
            if not req:
                continue

            while True:
                line = cl.readline()
                if not line or line == b"\r\n":
                    break

            try:
                parts = req.decode("utf-8").split()
                method = parts[0]
                path = parts[1]
            except Exception:
                method = "GET"
                path = "/"

            if method != "GET":
                cl.send(_http_response(b"Method not allowed", status="405 Method Not Allowed", content_type="text/plain"))
            elif path == "/" or path.startswith("/?"):
                cl.send(_http_response(_HTML.encode("utf-8")))
            elif path == "/fft":
                body = _json_fft_payload(streamer)
                cl.send(_http_response(body, content_type="application/json; charset=utf-8"))
            elif path == "/meta":
                body = _json_meta_payload()
                cl.send(_http_response(body, content_type="application/json; charset=utf-8"))
            else:
                cl.send(_http_response(b"Not found", status="404 Not Found", content_type="text/plain"))
        finally:
            try:
                cl.close()
            except Exception:
                pass


# Run on boot
main()
