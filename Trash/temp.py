
# =========================================================
# SECTION 1 — CONNECT TO WIFI
# =========================================================

import time
import network
import socket
import machine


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
# SECTION 2 — DETECT TEMPERATURE (ANALOG STREAM)
# =========================================================

# IMPORTANT: GP15 is NOT an ADC-capable pin on Pico/Pico W/Pico 2 W.
# For analog readings you must use one of the ADC GPIOs:
#   - GP26 (ADC0)
#   - GP27 (ADC1)
#   - GP28 (ADC2)
#
# Wire an analog temperature sensor/module to an ADC pin (example uses GP26 / ADC0):
# - VCC -> 3V3
# - GND -> GND
# - OUT -> GP26

ADC_PIN = 26  # GP26 / ADC0
SAMPLE_PERIOD_MS = 500
HISTORY_LEN = 60


adc = machine.ADC(ADC_PIN)

history = []  # list[(t_ms, raw_u16, volts, temp_f)]
latest = None
_last_sample_ms = 0


def _raw_to_volts(raw_u16: int) -> float:
	return (raw_u16 * 3.3) / 65535


def _volts_to_temp_c(volts: float) -> float:
	# The 37-in-1 “Analog temp module” is typically an NTC thermistor in a voltage divider.
	# This conversion assumes:
	# - VCC = 3.3V
	# - Fixed resistor R_FIXED = 10k to GND
	# - NTC thermistor from VCC to the ADC node
	# - NTC nominal R0 = 10k at 25°C, Beta = 3950
	#
	# If your module is wired differently, °C will be off, but raw/volts are still valid.
	VCC = 3.3
	R_FIXED = 10_000.0
	R0 = 10_000.0
	BETA = 3950.0
	T0_K = 25.0 + 273.15

	# Avoid division by zero for bad/floating readings.
	if volts <= 0.0:
		return -273.15
	if volts >= VCC:
		return -273.15

	# Divider math for: Vout = VCC * R_FIXED / (R_FIXED + R_NTC)
	R_ntc = R_FIXED * (VCC / volts - 1.0)

	# Beta equation: 1/T = 1/T0 + (1/B) * ln(R/R0)
	inv_T = (1.0 / T0_K) + (1.0 / BETA) * __import__("math").log(R_ntc / R0)
	T_K = 1.0 / inv_T
	return T_K - 273.15


def sample_temperature_if_due() -> None:
	global latest, _last_sample_ms
	now = time.ticks_ms()
	if time.ticks_diff(now, _last_sample_ms) < SAMPLE_PERIOD_MS:
		return
	_last_sample_ms = now

	raw = adc.read_u16()
	volts = _raw_to_volts(raw)
	temp_c = _volts_to_temp_c(volts)
	temp_f = (temp_c * 9.0 / 5.0) + 32.0
	latest = (now, raw, volts, temp_f)

	history.append(latest)
	if len(history) > HISTORY_LEN:
		del history[0]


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


def _render_page(ip: str, port: int) -> str:
	if latest is None:
		latest_html = "<p>No samples yet.</p>"
	else:
		t_ms, raw, volts, temp_f = latest
		latest_html = (
			"<ul>"
			f"<li>t_ms: {t_ms}</li>"
			f"<li>raw_u16: {raw}</li>"
			f"<li>volts: {volts:.4f} V</li>"
			f"<li>temp_f (approx): {temp_f:.2f} °F</li>"
			"</ul>"
		)

	rows = "\n".join(
		f"{t_ms}\t{raw}\t{volts:.4f}\t{temp_f:.2f}" for (t_ms, raw, volts, temp_f) in history[-20:]
	)

	return (
		"<!doctype html>"
		"<html><head>"
		"<meta charset='utf-8'>"
		"<meta http-equiv='refresh' content='2'>"
		"<title>Pico Temp Stream</title>"
		"</head><body>"
		"<h1>Pico Temperature Stream</h1>"
		f"<p>Open: <b>http://{ip}:{port}/</b></p>"
		"<h2>Latest</h2>"
		+ latest_html +
		"<h2>Recent (last 20)</h2>"
		"<pre>t_ms\traw_u16\tvolts\ttemp_f\n" + rows + "</pre>"
		"</body></html>"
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
	s.settimeout(0.25)
	print("Serving on", f"http://{ip}:{port}/")

	while True:
		# Keep sampling even when no one is connected.
		sample_temperature_if_due()
		try:
			cl, _ = s.accept()
		except OSError:
			continue

		try:
			# Minimal request read (just enough to get the first line).
			request_line = cl.readline()
			# Consume headers quickly.
			while True:
				line = cl.readline()
				if not line or line == b"\r\n":
					break

			# Always show latest state; no routing needed for MVP.
			sample_temperature_if_due()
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

