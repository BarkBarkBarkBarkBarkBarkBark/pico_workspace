
# =========================================================
# SECTION 1 — CONNECT TO WIFI
# =========================================================

import time
import network
import socket
import machine
import math
import array


WIFI_SSID = input("Wifi Network: ")
WIFI_PASSWORD = input("Wifi Password: ")


def connect_to_wifi() -> str:
	sta = network.WLAN(network.STA_IF)
	sta.active(True)
	sta.connect(WIFI_SSID, WIFI_PASSWORD)
	while not sta.isconnected():
		time.sleep(0.25)
	ip = sta.ifconfig()[0]
	print("WiFi connected:", ip)
	return ip


# =========================================================
# SECTION 2 — ANALOG MICROPHONE (AUDIO STREAM)
# =========================================================

# IMPORTANT: GP15 is NOT an ADC-capable pin on Pico/Pico W/Pico 2 W.
# For analog readings you must use one of the ADC GPIOs:
#   - GP26 (ADC0)
#   - GP27 (ADC1)
#   - GP28 (ADC2)

# Wire your analog mic module to an ADC pin (example uses GP26 / ADC0):
# - VCC -> 3V3
# - GND -> GND
# - OUT -> GP26

ADC_PIN = 26  # GP26 / ADC0

# Audio sampling settings
# Keep this modest so the web server can reliably stream data.
SAMPLE_RATE_HZ = 1000
WAVE_WINDOW_MS = 100

# Scrolling display settings (fixed vertical scale so relative amplitude is visible)
DISPLAY_WINDOW_S = 1
Y_SCALE_VOLTS = 0.20  # ± volts shown in the waveform plot

WAVE_LEN = int(SAMPLE_RATE_HZ * WAVE_WINDOW_MS / 1000)
if WAVE_LEN < 10:
	WAVE_LEN = 10

STREAM_LEN = int(SAMPLE_RATE_HZ * DISPLAY_WINDOW_S)
if STREAM_LEN < WAVE_LEN:
	STREAM_LEN = WAVE_LEN

SAMPLE_INTERVAL_US = int(1_000_000 / SAMPLE_RATE_HZ)

# dB calculation / history
LEVEL_PERIOD_MS = 200
HISTORY_LEN = 60


adc = machine.ADC(ADC_PIN)

# Ring buffer of raw 16-bit ADC samples (0..65535)
wave = array.array("H", [0] * WAVE_LEN)
wave_i = 0
wave_filled = False

# Ring buffer for scrolling display (~5 seconds)
stream = array.array("H", [0] * STREAM_LEN)
stream_i = 0
sample_seq = 0  # monotonically increasing sample counter

# DC bias estimator (for centering the waveform)
bias_raw = 32768.0
BIAS_ALPHA = 0.002

history = []  # list[(t_ms, vrms, dbfs)]
latest = None
_last_sample_us = time.ticks_us()
_last_level_ms = 0

# Console debug
DEBUG_PRINT_MS = 500
_last_debug_ms = 0


def _raw_to_volts(raw_u16: int) -> float:
	return (raw_u16 * 3.3) / 65535


def _push_wave_sample(raw_u16: int) -> None:
	global wave_i, wave_filled
	wave[wave_i] = raw_u16
	wave_i += 1
	if wave_i >= WAVE_LEN:
		wave_i = 0
		wave_filled = True


def _push_stream_sample(raw_u16: int) -> None:
	global stream_i, sample_seq, bias_raw
	sample_seq += 1
	stream[stream_i] = raw_u16
	stream_i += 1
	if stream_i >= STREAM_LEN:
		stream_i = 0
	bias_raw += BIAS_ALPHA * (raw_u16 - bias_raw)


def sample_audio_if_due(max_samples: int = 8) -> None:
	"""Keep the wave ring buffer filled without blocking networking.

	max_samples caps work per call so HTTP stays responsive.
	"""
	global _last_sample_us
	now = time.ticks_us()
	n = 0
	while n < max_samples and time.ticks_diff(now, _last_sample_us) >= SAMPLE_INTERVAL_US:
		raw = adc.read_u16()
		_push_wave_sample(raw)
		_push_stream_sample(raw)
		_last_sample_us = time.ticks_add(_last_sample_us, SAMPLE_INTERVAL_US)
		n += 1


def _stream_samples_since(since_seq: int, max_return: int = 1500) -> tuple:
	"""Return (start_seq, now_seq, samples) from the stream ring buffer."""
	now_seq = sample_seq
	if now_seq <= 0:
		return (1, 0, [])

	oldest_seq = max(1, now_seq - STREAM_LEN + 1)
	start_seq = since_seq
	if start_seq < oldest_seq:
		start_seq = oldest_seq
	if start_seq > now_seq:
		return (now_seq + 1, now_seq, [])

	count = now_seq - start_seq + 1
	if count > max_return:
		start_seq = now_seq - max_return + 1
		count = max_return

	samples = []
	for seq in range(start_seq, start_seq + count):
		offset = now_seq - seq
		idx = (stream_i - 1 - offset) % STREAM_LEN
		samples.append(int(stream[idx]))
	return (start_seq, now_seq, samples)


def _wave_ordered_list() -> list:
	"""Return samples oldest->newest as a Python list (for JSON)."""
	if not wave_filled:
		return list(wave[:wave_i])
	# Oldest sample is at wave_i (next to be overwritten)
	return list(wave[wave_i:]) + list(wave[:wave_i])


def _compute_level_from_wave() -> tuple:
	"""Compute (vrms, dbfs) from the most recent waveform window."""
	samples = _wave_ordered_list()
	count = len(samples)
	if count < 10:
		return (0.0, -120.0)

	# Convert to centered volts (remove DC bias)
	mean_raw = sum(samples) / count
	acc = 0.0
	for raw in samples:
		dv = (raw - mean_raw) * (3.3 / 65535)
		acc += dv * dv
	vrms = math.sqrt(acc / count)

	# dBFS-ish reference: full-scale centered sine has peak ~= 3.3/2, rms = peak/sqrt(2)
	v_bias = 3.3 / 2
	v_ref_rms = v_bias / math.sqrt(2)
	if vrms <= 1e-12:
		return (vrms, -120.0)
	dbfs = 20.0 * math.log10(vrms / v_ref_rms)
	if dbfs < -120.0:
		dbfs = -120.0
	return (vrms, dbfs)


def update_level_if_due() -> None:
	global latest, _last_level_ms, _last_debug_ms
	now_ms = time.ticks_ms()
	if time.ticks_diff(now_ms, _last_level_ms) < LEVEL_PERIOD_MS:
		return
	_last_level_ms = now_ms

	vrms, dbfs = _compute_level_from_wave()
	latest = (now_ms, vrms, dbfs)
	history.append(latest)
	if len(history) > HISTORY_LEN:
		del history[0]

	# Periodic console stream so we can verify mic is alive.
	if time.ticks_diff(now_ms, _last_debug_ms) >= DEBUG_PRINT_MS:
		_last_debug_ms = now_ms
		# Show: seq, last raw sample, bias, vrms, dbfs
		last_raw = int(wave[wave_i - 1]) if (wave_filled or wave_i > 0) else None
		print(
			"mic",
			"seq=", sample_seq,
			"raw=", last_raw,
			"bias=", int(bias_raw),
			"vrms=", "%.4f" % vrms,
			"dbfs=", "%.1f" % dbfs,
		)


# =========================================================
# SECTION 3 — PUBLISH RESULTS ON WEB PAGE
# =========================================================


def _http_response(body: str, content_type: str = "text/html") -> bytes:
	body_bytes = body.encode("utf-8")
	headers = (
		"HTTP/1.0 200 OK\r\n"
		f"Content-Type: {content_type}; charset=utf-8\r\n"
		f"Content-Length: {len(body_bytes)}\r\n"
		"Connection: close\r\n"
		"Cache-Control: no-store\r\n"
		"\r\n"
	)
	return headers.encode("utf-8") + body_bytes


def _json_response(obj: str) -> bytes:
	# obj should already be JSON text
	return _http_response(obj, content_type="application/json")


_request_query = {}


def _render_page(ip: str, port: int) -> str:
	if latest is None:
		latest_html = "<p>No level computed yet.</p>"
	else:
		t_ms, vrms, dbfs = latest
		latest_html = (
			"<ul>"
			f"<li>t_ms: {t_ms}</li>"
			f"<li>vrms (AC, approx): {vrms:.4f} V</li>"
			f"<li>level (dBFS, approx): {dbfs:.1f} dB</li>"
			"</ul>"
		)

	rows = "\n".join(
		f"{t_ms}\t{vrms:.5f}\t{dbfs:.1f}" for (t_ms, vrms, dbfs) in history[-20:]
	)

	# Simple canvas plot updated by polling /wave.json
	return (
		"<!doctype html>"
		"<html><head>"
		"<meta charset='utf-8'>"
		"<meta name='viewport' content='width=device-width, initial-scale=1'>"
		"<title>Pico Mic Stream</title>"
		"</head><body>"
		"<h1>Pico Microphone Stream</h1>"
		f"<p>Open: <b>http://{ip}:{port}/</b></p>"
		"<h2>Latest Level</h2>"
		+ latest_html +
		"<h2>Waveform (scrolling; last 1 s shown left of playhead)</h2>"
		"<canvas id='wave' width='900' height='260' style='max-width:100%; border:1px solid #999'></canvas>"
		"<p>Sampling: <span id='sr'></span> Hz, Window: <span id='win'></span> s, Scale: ±<span id='ys'></span> V</p>"
		"<p>Status: rx <span id='n'></span> samples, now_seq <span id='seq'></span></p>"
		"<p>Live level: <span id='db'></span> dBFS (approx)</p>"
		"<script>"
		"const canvas=document.getElementById('wave');"
		"const ctx=canvas.getContext('2d');"
		"let lastSeq=0;\n"
		"let buf=[];\n"
		"let bufStartSeq=0;\n"
		"let sampleRate=0;\n"
		"let winS=0;\n"
		"let yScale=0.2;\n"
		"let biasRaw=32768;\n"
		"function clamp(v,a,b){return v<a?a:(v>b?b:v);}\n"
		"function appendChunk(startSeq, nowSeq, samples){\n"
		"  if(!samples || !samples.length){ lastSeq=nowSeq; return; }\n"
		"  if(!buf.length){\n"
		"    buf=samples.slice();\n"
		"    bufStartSeq=startSeq;\n"
		"    lastSeq=nowSeq;\n"
		"    return;\n"
		"  }\n"
		"  const expectedNext=bufStartSeq + buf.length;\n"
		"  if(startSeq > expectedNext){\n"
		"    // gap: reset\n"
		"    buf=samples.slice();\n"
		"    bufStartSeq=startSeq;\n"
		"    lastSeq=nowSeq;\n"
		"    return;\n"
		"  }\n"
		"  let skip=Math.max(0, expectedNext - startSeq);\n"
		"  for(let i=skip;i<samples.length;i++){buf.push(samples[i]);}\n"
		"  const maxLen=Math.floor(winS*sampleRate);\n"
		"  if(buf.length > maxLen){\n"
		"    const drop=buf.length - maxLen;\n"
		"    buf=buf.slice(drop);\n"
		"    bufStartSeq += drop;\n"
		"  }\n"
		"  lastSeq=nowSeq;\n"
		"}\n"
		"function draw(){\n"
		"  const w=canvas.width, h=canvas.height;\n"
		"  ctx.clearRect(0,0,w,h);\n"
		"  if(!sampleRate || !winS){return;}\n"
		"  const playX=w/2;\n"
		"  const pxPerS=(w/2)/winS; // 5s fits into left half\n"
		"  const topPad=16, botPad=18;\n"
		"  const plotH=h-topPad-botPad;\n"
		"  const midY=topPad+plotH/2;\n"
		"  ctx.font='12px sans-serif';\n"
		"  ctx.fillStyle='#333';\n"
		"  ctx.strokeStyle='#ddd';\n"
		"  const ticks=[-yScale,-yScale/2,0,yScale/2,yScale];\n"
		"  for(const v of ticks){\n"
		"    const y=midY - (v/yScale)*(plotH/2);\n"
		"    ctx.beginPath(); ctx.moveTo(0,y); ctx.lineTo(w,y); ctx.stroke();\n"
		"    ctx.fillText(v.toFixed(2)+'V', 4, y-2);\n"
		"  }\n"
		"  // time axis labels\n"
		"  ctx.fillText((-winS).toFixed(1)+'s', 4, h-4);\n"
		"  ctx.fillText('0.0s', playX+4, h-4);\n"
		"  // playhead\n"
		"  ctx.strokeStyle='#aaa';\n"
		"  ctx.beginPath(); ctx.moveTo(playX, topPad); ctx.lineTo(playX, topPad+plotH); ctx.stroke();\n"
		"  if(!buf.length || !lastSeq){return;}\n"
		"  ctx.strokeStyle='#000';\n"
		"  ctx.beginPath();\n"
		"  let started=false;\n"
		"  for(let i=0;i<buf.length;i++){\n"
		"    const seq=bufStartSeq+i;\n"
		"    const ageS=(seq-lastSeq)/sampleRate;\n"
		"    if(ageS < -winS || ageS > 0){continue;}\n"
		"    const x=playX + ageS*pxPerS;\n"
		"    const dv=((buf[i]-biasRaw)*(3.3/65535));\n"
		"    const z=clamp(dv/yScale, -1, 1);\n"
		"    const y=midY - z*(plotH/2);\n"
		"    if(!started){ctx.moveTo(x,y); started=true;} else {ctx.lineTo(x,y);}\n"
		"  }\n"
		"  ctx.stroke();\n"
		"}\n"
		"async function tick(){\n"
		"  try{\n"
		"    const r=await fetch('/wave.json',{cache:'no-store'});\n"
		"    const j=await r.json();\n"
		"    sampleRate=j.sample_rate_hz;\n"
		"    winS=j.window_s;\n"
		"    yScale=j.y_scale_volts;\n"
		"    biasRaw=j.bias_raw;\n"
		"    document.getElementById('sr').textContent=sampleRate;\n"
		"    document.getElementById('win').textContent=winS;\n"
		"    document.getElementById('ys').textContent=yScale.toFixed(2);\n"
		"    document.getElementById('n').textContent=j.samples.length;\n"
		"    document.getElementById('seq').textContent=j.now_seq;\n"
		"    document.getElementById('db').textContent=(j.dbfs===null?'--':j.dbfs.toFixed(1));\n"
		"    // Simple mode: server returns the whole visible window each time\n"
		"    buf=j.samples;\n"
		"    bufStartSeq=j.start_seq;\n"
		"    lastSeq=j.now_seq;\n"
		"    draw();\n"
		"  }catch(e){}\n"
		"  setTimeout(tick, 250);\n"
		"}\n"
		"tick();"
		"</script>"
		"<h2>Recent Levels (last 20)</h2>"
		"<pre>t_ms\tvrms\tdbfs\n" + rows + "</pre>"
		"</body></html>"
	)


def _render_wave_json() -> str:
	# Minimal JSON without importing ujson (works on most MicroPython builds)
	# Simple mode: always return the full visible window.
	now_seq = sample_seq
	start_seq = max(1, now_seq - STREAM_LEN + 1)
	start_seq, now_seq, samples = _stream_samples_since(start_seq, max_return=STREAM_LEN)
	vrms = None
	dbfs = None
	if latest is not None:
		_, vrms, dbfs = latest

	# Use compact JSON: raw samples as ints
	return (
		"{" \
		+ '"sample_rate_hz":' + str(SAMPLE_RATE_HZ) + "," \
		+ '"window_s":' + str(DISPLAY_WINDOW_S) + "," \
		+ '"y_scale_volts":' + ("%.3f" % Y_SCALE_VOLTS) + "," \
		+ '"bias_raw":' + ("%.1f" % bias_raw) + "," \
		+ '"start_seq":' + str(start_seq) + "," \
		+ '"now_seq":' + str(now_seq) + "," \
		+ '"vrms":' + ("null" if vrms is None else ("%.6f" % vrms)) + "," \
		+ '"dbfs":' + ("null" if dbfs is None else ("%.3f" % dbfs)) + "," \
		+ '"samples":[' + ",".join(str(s) for s in samples) + "]" \
		+ "}"
	)


def serve_web(ip: str, port: int = 80) -> None:
	addr = socket.getaddrinfo("0.0.0.0", port)[0][-1]
	s = socket.socket()
	try:
		s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
	except Exception:
		pass
	s.bind(addr)
	s.listen(1)
	# Non-blocking accept so we can keep sampling audio.
	s.settimeout(0)
	print("Serving on", f"http://{ip}:{port}/")

	while True:
		# Keep audio sampling + level calculation even when no one is connected.
		sample_audio_if_due()
		update_level_if_due()
		try:
			cl, _ = s.accept()
		except OSError:
			# No pending connection.
			time.sleep_ms(1)
			continue

		try:
			# Minimal request read (just enough to get the first line).
			request_line = cl.readline()
			# Consume headers quickly.
			while True:
				line = cl.readline()
				if not line or line == b"\r\n":
					break

			# Routing: waveform JSON endpoint vs main page.
			path = b"/"
			try:
				if request_line:
					parts = request_line.split()
					if len(parts) >= 2:
						path = parts[1]
			except Exception:
				path = b"/"

			# Split query string (very small parser)
			global _request_query
			_request_query = {}
			try:
				if b"?" in path:
					base, qs = path.split(b"?", 1)
					path = base
					for part in qs.split(b"&"):
						if not part:
							continue
						if b"=" in part:
							k, v = part.split(b"=", 1)
						else:
							k, v = part, b""
						try:
							_request_query[k.decode()] = v.decode()
						except Exception:
							pass
			except Exception:
				_request_query = {}

			# Update right before serving for freshest values.
			sample_audio_if_due(max_samples=128)
			update_level_if_due()

			if path == b"/wave" or path == b"/wave.json":
				# Light debug: prove requests are arriving + payload has samples
				if (sample_seq % (SAMPLE_RATE_HZ // 2 if SAMPLE_RATE_HZ >= 2 else 1)) == 0:
					print("/wave.json", "seq=", sample_seq, "len=", STREAM_LEN)
				cl.send(_json_response(_render_wave_json()))
			else:
				body = _render_page(ip, port)
				cl.send(_http_response(body))
		except Exception as exc:
			try:
				cl.send(_http_response(f"<pre>Error: {exc}</pre>"))
			except Exception:
				pass
		finally:
			try:
				cl.close()
			except Exception:
				pass


def main() -> None:
	ip = connect_to_wifi()
	serve_web(ip, port=80)


main()

