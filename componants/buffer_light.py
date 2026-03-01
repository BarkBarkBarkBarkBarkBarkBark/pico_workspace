from machine import Pin
import neopixel
import utime

"""
SN74AHCT125 wiring for 3.3V Pico -> 5V LED strip data:

Pico GP15 (DATA_PIN)  ->  SN74AHCT125 1A
SN74AHCT125 1Y        ->  LED strip DIN
SN74AHCT125 1OE       ->  GND   (OE is active-low; tie low to enable)
SN74AHCT125 VCC       ->  +5V
SN74AHCT125 GND       ->  GND

IMPORTANT: Pico GND, LED strip GND, and SN74AHCT125 GND must all be common.
Add a 0.1uF cap between VCC and GND near the SN74AHCT125.
(Recommended: 220-470 ohm series resistor from 1Y to DIN, close to the strip.)
"""

DATA_PIN = 15   # GP15 (physical header pin 20)
NUM_LEDS = 60   # change to match your strip
BRIGHTNESS = 48 # 0..255

STEP = 4
FRAME_MS = 10

def _clamp_u8(x):
	if x < 0:
		return 0
	if x > 255:
		return 255
	return int(x)

def _lerp(a, b, t_u8):
	return (a * (255 - t_u8) + b * t_u8) // 255

def _lerp_rgb(c1, c2, t_u8):
	return (
		_lerp(c1[0], c2[0], t_u8),
		_lerp(c1[1], c2[1], t_u8),
		_lerp(c1[2], c2[2], t_u8),
	)

def _pastelize(rgb, amount):
	return (
		_clamp_u8(_lerp(rgb[0], 255, amount)),
		_clamp_u8(_lerp(rgb[1], 255, amount)),
		_clamp_u8(_lerp(rgb[2], 255, amount)),
	)

PALETTE = (
	(255, 80, 170),
	(190, 80, 255),
	(120, 140, 255),
	(60, 220, 200),
)

def palette_color(pos_u16):
	n = len(PALETTE)
	span = 65536 // n
	idx = pos_u16 // span
	if idx >= n:
		idx = n - 1
	next_idx = 0 if idx == n - 1 else (idx + 1)
	local = pos_u16 - (idx * span)
	t = (local * 255) // (span - 1)
	return _lerp_rgb(PALETTE[idx], PALETTE[next_idx], t)

def scale(rgb, b):
	r, g, bb = rgb
	return ((r * b) // 255, (g * b) // 255, (bb * b) // 255)

# Optional: drive the data pin low briefly before NeoPixel init
data = Pin(DATA_PIN, Pin.OUT)
data.value(0)
utime.sleep_ms(50)

np = neopixel.NeoPixel(data, NUM_LEDS)

offset = 0
while True:
	for i in range(NUM_LEDS):
		pos = (offset + (i * 65536 // NUM_LEDS)) & 0xFFFF
		c = palette_color(pos)
		c = _pastelize(c, 120)
		np[i] = scale(c, BRIGHTNESS)
	np.write()
	offset = (offset + (STEP * 256)) & 0xFFFF
	utime.sleep_ms(FRAME_MS)