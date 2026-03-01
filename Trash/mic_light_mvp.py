"""mic_light_mvp.py — Minimal Pico 2 W I2S FFT web spectrogram

Use with MicroPico
- Right click this file → "Run this file on Pico".
- Edit WIFI_SSID / WIFI_PASSWORD below.

Why this works better than the larger script
- Uses socket.recv() (more reliable than cl.readline() on MicroPython sockets).
- Runs audio capture in a background thread so HTTP keeps responding even if I2S blocks.

Wiring (Pico 2 W → INMP441)
- 3V3(OUT) → VDD
- GND      → GND
- GP10     → SCK/BCLK
- GP11     → WS/LRCLK  (RP2 requires WS = BCLK + 1)
- GP12     → SD        (mic data out into Pico)
- L/R (SEL): set to LEFT slot (often GND). MicroPython MONO reads LEFT.
"""

import time
import network
import socket

from array import array

WIFI_SSID = input("imput_wifi_network: ")
WIFI_PASSWORD = input("Wifi Password: ")
HTTP_PORT = 8080

PIN_I2S_BCLK = 10
PIN_I2S_WS = 11
PIN_I2S_SD = 12
I2S_ID = 0

SAMPLE_RATE_HZ = 5_000
BITS_PER_SAMPLE = 32
FFT_SIZE = 256
HOP_SIZE = 128
OUTPUT_BINS = 64
SAMPLE_SHIFT_RIGHT = 8
I2S_IBUF_BYTES = 16 * 1024

UPDATE_RATE_HZ = 20
EPS = 1e-7

latest_bins = array("f", [-120.0] * OUTPUT_BINS)
latest_ts_ms = 0
latest_peak_db = -120.0
latest_rms_dbfs = -120.0
latest_rms = 0
latest_read_bytes = 0
latest_s_min = 0
latest_s_max = 0
latest_s_absmax = 0
latest_chan = "L"
latest_s_absmax_l = 0
latest_s_absmax_r = 0
latest_transitions = 0
latest_stuck = True
audio_ok = False
audio_err = ""


def connect_wifi(timeout_s=20):
    if not WIFI_SSID or not WIFI_PASSWORD:
        raise RuntimeError("Set WIFI_SSID and WIFI_PASSWORD in this file")

    sta = network.WLAN(network.STA_IF)
    sta.active(True)
    if not sta.isconnected():
        print("Connecting WiFi…")
        sta.connect(WIFI_SSID, WIFI_PASSWORD)
        t0 = time.time()
        while not sta.isconnected():
            if time.time() - t0 > timeout_s:
                raise RuntimeError("WiFi connect timeout")
            time.sleep(0.2)

    ip = sta.ifconfig()[0]
    print("WiFi connected:", ip)
    return ip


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
        self._tw = self._build_twiddles(n)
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
            wr, wi = self._tw[stage]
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
        global latest_bins, latest_ts_ms, latest_peak_db, latest_rms_dbfs, latest_rms

        now = time.ticks_ms()
        if time.ticks_diff(now, self.last_update_ms) < self.period_ms:
            return
        self.last_update_ms = now

        ridx = self.ring_idx
        ring = self.ring
        w = self.window
        frame = self.frame

        import math

        # Remove DC offset so "stuck" / constant signals don't look like audio.
        mean = 0.0
        for i in range(FFT_SIZE):
            src = ridx + i
            if src >= FFT_SIZE:
                src -= FFT_SIZE
            mean += ring[src]
        mean /= float(FFT_SIZE)

        # Time-domain indicator (RMS) of the AC component.
        sumsq = 0.0
        for i in range(FFT_SIZE):
            src = ridx + i
            if src >= FFT_SIZE:
                src -= FFT_SIZE
            v = float(ring[src]) - mean
            sumsq += v * v
            frame[i] = v * w[i]

        rms = math.sqrt(sumsq / float(FFT_SIZE))
        latest_rms = int(rms)
        # Approximate dBFS assuming effective 24-bit after SAMPLE_SHIFT_RIGHT.
        # Full scale ~= 2^23.
        rms_dbfs = 20.0 * math.log10((rms / 8388608.0) + EPS)
        if rms_dbfs < -120.0:
            rms_dbfs = -120.0
        latest_rms_dbfs = rms_dbfs

        self.fft.fft_real_inplace(frame)
        re = self.fft.re
        im = self.fft.im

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


def _bytes_to_i32_le(buf, out_i32):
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
    global latest_read_bytes, latest_s_min, latest_s_max, latest_s_absmax
    global latest_chan, latest_s_absmax_l, latest_s_absmax_r
    global latest_transitions, latest_stuck

    try:
        from machine import I2S, Pin

        if PIN_I2S_WS != PIN_I2S_BCLK + 1:
            raise ValueError("RP2 I2S requires WS=BCLK+1")

        # Many I2S MEMS mics (e.g. INMP441) can output on LEFT or RIGHT slot.
        # Using STEREO lets us auto-detect which channel actually carries data.
        i2s = I2S(
            I2S_ID,
            sck=Pin(PIN_I2S_BCLK),
            ws=Pin(PIN_I2S_WS),
            sd=Pin(PIN_I2S_SD),
            mode=I2S.RX,
            bits=BITS_PER_SAMPLE,
            format=I2S.STEREO,
            rate=SAMPLE_RATE_HZ,
            ibuf=I2S_IBUF_BYTES,
        )

        hop_bytes = bytearray(HOP_SIZE * 8)
        hop_mv = memoryview(hop_bytes)
        hop_i32_l = array("i", [0] * HOP_SIZE)
        hop_i32_r = array("i", [0] * HOP_SIZE)
        stream = FFTStream()
        chan_is_right = False

        audio_ok = True
        audio_err = ""
        print("Audio worker started")

        while True:
            # Some MicroPython builds return partial reads; fill the hop buffer.
            filled = 0
            while filled < len(hop_bytes):
                n = i2s.readinto(hop_mv[filled:])
                if not n:
                    continue
                filled += n

            latest_read_bytes = filled

            # Decode interleaved little-endian stereo: [L0][R0][L1][R1]...
            j = 0
            for i in range(HOP_SIZE):
                # Left
                b0 = hop_bytes[j]
                b1 = hop_bytes[j + 1]
                b2 = hop_bytes[j + 2]
                b3 = hop_bytes[j + 3]
                v = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
                if v & 0x80000000:
                    v -= 0x100000000
                hop_i32_l[i] = v

                # Right
                b0 = hop_bytes[j + 4]
                b1 = hop_bytes[j + 5]
                b2 = hop_bytes[j + 6]
                b3 = hop_bytes[j + 7]
                v = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
                if v & 0x80000000:
                    v -= 0x100000000
                hop_i32_r[i] = v
                j += 8

            # Stats + auto-select channel.
            sh = SAMPLE_SHIFT_RIGHT
            absmax_l = 0
            absmax_r = 0
            for i in range(HOP_SIZE):
                vl = hop_i32_l[i] >> sh
                vr = hop_i32_r[i] >> sh
                avl = -vl if vl < 0 else vl
                avr = -vr if vr < 0 else vr
                if avl > absmax_l:
                    absmax_l = avl
                if avr > absmax_r:
                    absmax_r = avr
            latest_s_absmax_l = int(absmax_l)
            latest_s_absmax_r = int(absmax_r)

            # Switch to whichever channel clearly has signal.
            if absmax_r > (absmax_l * 2) and absmax_r > 0:
                chan_is_right = True
            elif absmax_l > (absmax_r * 2) and absmax_l > 0:
                chan_is_right = False

            hop_sel = hop_i32_r if chan_is_right else hop_i32_l
            latest_chan = "R" if chan_is_right else "L"

            # Quick stats for the selected channel.
            smin = 2147483647
            smax = -2147483648
            absmax = 0
            transitions = 0
            prev = 0
            has_prev = False
            for i in range(HOP_SIZE):
                v = hop_sel[i] >> sh
                if v < smin:
                    smin = v
                if v > smax:
                    smax = v
                av = -v if v < 0 else v
                if av > absmax:
                    absmax = av
                if has_prev:
                    if v != prev:
                        transitions += 1
                else:
                    has_prev = True
                prev = v
            latest_s_min = int(smin)
            latest_s_max = int(smax)
            latest_s_absmax = int(absmax)
            latest_transitions = int(transitions)
            latest_stuck = True if (transitions == 0 or smin == smax) else False

            stream.push_i32(hop_sel)
            stream.update_bins_if_due()

    except Exception as exc:
        audio_ok = False
        audio_err = str(exc)
        print("Audio worker error:", exc)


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
    <div id='status'>stuck...</div>
  <canvas id='spec' width='512' height='256'></canvas>
  <script>
        (function(){
            // ES5-friendly script (no async/await, template strings, arrow funcs).
            var statusEl = document.getElementById('status');
            statusEl.textContent = 'JS loaded; starting poll…';

            var c = document.getElementById('spec');
            var ctx = null;
            try {
                ctx = c.getContext('2d');
            } catch (e) {
                statusEl.textContent = 'Canvas init failed: ' + e;
                return;
            }

            function clamp(x, a, b){ return Math.max(a, Math.min(b, x)); }
            function colorForDb(db){
                var t = clamp((db + 90) / 70, 0, 1);
                var r = Math.floor(255 * clamp((t - 0.60) / 0.40, 0, 1));
                var g = Math.floor(255 * clamp((t - 0.30) / 0.70, 0, 1));
                var bb = Math.floor(255 * clamp(1.0 - (t - 0.85) / 0.15, 0, 1));
                return 'rgb(' + r + ',' + g + ',' + bb + ')';
            }
            function drawColumn(bins){
                ctx.drawImage(c, -1, 0);
                var n = bins.length;
                var rowH = c.height / n;
                for (var i = 0; i < n; i++){
                    var db = bins[n - 1 - i];
                    ctx.fillStyle = colorForDb(db);
                    ctx.fillRect(c.width - 1, i * rowH, 1, Math.ceil(rowH));
                }
            }

            var lastGoodAt = 0;
            function getJson(url, cbOk, cbErr){
                var x = new XMLHttpRequest();
                x.open('GET', url, true);
                x.setRequestHeader('Cache-Control', 'no-store');
                x.onreadystatechange = function(){
                    if (x.readyState !== 4) return;
                    if (x.status >= 200 && x.status < 300){
                        try { cbOk(JSON.parse(x.responseText)); }
                        catch(e){ cbErr(e); }
                    } else {
                        cbErr('HTTP ' + x.status);
                    }
                };
                x.onerror = function(){ cbErr('XHR error'); };
                try { x.send(); } catch(e) { cbErr(e); }
            }

            function tick(){
                getJson('/fft', function(j){
                    lastGoodAt = Date.now();
                    var age = 0;
                    if (lastGoodAt) age = Math.max(0, Date.now() - lastGoodAt);
                    var rms = (j.rms_dbfs == null) ? 'n/a' : (Math.round(j.rms_dbfs * 10) / 10).toFixed(1);
                    var signal = (j.rms_dbfs != null && j.rms_dbfs > -70) ? 'YES' : 'no';

                    statusEl.textContent =
                        'server_ts_ms: ' + j.ts_ms + '\n' +
                        'audio_ok: ' + j.audio_ok + (j.audio_err ? ('\n' + j.audio_err) : '') + '\n' +
                        'chan: ' + j.chan + '  absmax(L/R): ' + j.s_absmax_l + '/' + j.s_absmax_r + '\n' +
                        'stuck: ' + (j.stuck ? 'YES' : 'no') + '  transitions: ' + j.transitions + (j.stuck ? ('\n' + 'DATA STUCK: check SD/VDD/GND solder') : '') + '\n' +
                        'rms_dbfs: ' + rms + '  signal: ' + signal + '\n' +
                        'peak_db: ' + (Math.round(j.peak_db * 10) / 10).toFixed(1) + '\n' +
                        'read_bytes: ' + j.read_bytes + '  absmax(sel): ' + j.s_absmax + '\n' +
                        'min/max(sel): ' + j.s_min + '/' + j.s_max + '\n' +
                        'last_update_age_ms: ' + Math.round(age);

                    if (j.bins && j.bins.length) drawColumn(j.bins);
                }, function(e){
                    statusEl.textContent = 'poll /fft failed: ' + e;
                });
            }

            tick();
            setInterval(tick, 100);
        })();
  </script>
</body>
</html>
"""

HTML_BYTES = HTML.encode("utf-8")


def _send_all(sock, data):
    # MicroPython sockets may send only a prefix; loop until complete.
    # Also handle short/zero writes by yielding briefly and retrying.
    mv = memoryview(data)
    total = 0
    retries = 0
    chunk = 1024
    while total < len(data):
        try:
            sent = sock.send(mv[total : total + chunk])
        except OSError:
            sent = 0

        if sent is None or sent <= 0:
            retries += 1
            if retries >= 50:
                raise OSError("send timeout")
            try:
                time.sleep_ms(10)
            except Exception:
                time.sleep(0.01)
            continue

        total += sent
        retries = 0


def http_send(cl, status, content_type, body_bytes):
    hdr = (
        "HTTP/1.0 " + status + "\r\n"
        "Content-Type: " + content_type + "\r\n"
        "Content-Length: " + str(len(body_bytes)) + "\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    )
    _send_all(cl, hdr.encode("utf-8"))
    _send_all(cl, body_bytes)


def json_fft_payload():
    bins_s = ",".join("{:.1f}".format(b) for b in latest_bins)
    body = (
        "{"
        '"ts_ms":' + str(latest_ts_ms) + ","
        '"peak_db":' + ("{:.1f}".format(latest_peak_db)) + ","
        '"rms_dbfs":' + ("{:.1f}".format(latest_rms_dbfs)) + ","
        '"rms":' + str(latest_rms) + ","
        '"read_bytes":' + str(latest_read_bytes) + ","
        '"s_min":' + str(latest_s_min) + ","
        '"s_max":' + str(latest_s_max) + ","
        '"s_absmax":' + str(latest_s_absmax) + ","
        '"chan":' + '"' + latest_chan + '"' + ","
        '"s_absmax_l":' + str(latest_s_absmax_l) + ","
        '"s_absmax_r":' + str(latest_s_absmax_r) + ","
        '"transitions":' + str(latest_transitions) + ","
        '"stuck":' + ("true" if latest_stuck else "false") + ","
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
            # Slightly longer timeout helps avoid partial/truncated responses over WiFi.
            try:
                cl.settimeout(5.0)
            except Exception:
                pass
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
            elif path == b"/" or path.startswith(b"/?"):
                http_send(cl, "200 OK", "text/html; charset=utf-8", HTML_BYTES)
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
