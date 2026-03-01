from machine import Pin
import neopixel
import utime


DATA_PIN = 15   # GP15 (physical header pin 20)
NUM_LEDS = 60   # change to match your 1m strip (often 30/60/144)

# Keep this low unless you have a strong 5V supply.
BRIGHTNESS = 250  # 0..255

# Speed controls (bigger = faster)
STEP = 4         # hue/phase step per frame
FRAME_MS = 10    # smaller = faster (10ms ~= 100 FPS)


def _clamp_u8(x):
	if x < 0:
		return 0
	if x > 255:
		return 255
	return int(x)


def _lerp(a, b, t_u8):
	# t_u8: 0..255
	return (a * (255 - t_u8) + b * t_u8) // 255


def _lerp_rgb(c1, c2, t_u8):
	return (
		_lerp(c1[0], c2[0], t_u8),
		_lerp(c1[1], c2[1], t_u8),
		_lerp(c1[2], c2[2], t_u8),
	)


def _pastelize(rgb, amount):
	# amount: 0..255, higher = more white mixed in
	return (
		_clamp_u8(_lerp(rgb[0], 255, amount)),
		_clamp_u8(_lerp(rgb[1], 255, amount)),
		_clamp_u8(_lerp(rgb[2], 255, amount)),
	)


# Pastel pink/purple with a touch of teal.
PALETTE = (
	(255, 80, 170),  # pink
	(190, 80, 255),  # purple
	(120, 140, 255), # periwinkle
	(60, 220, 200),  # teal
)


def palette_color(pos_u16):
	# pos_u16: 0..65535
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


np = neopixel.NeoPixel(Pin(DATA_PIN, Pin.OUT), NUM_LEDS)

# Smooth, fluid ombre (gradient) that drifts slowly.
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
