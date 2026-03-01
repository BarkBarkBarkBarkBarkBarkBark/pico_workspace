import machine, neopixel, time

NUM_LEDS = 60  # change to your strip length
PIN = 15       # data pin

strip = neopixel.NeoPixel(machine.Pin(PIN), NUM_LEDS)

# If colors look wrong, your strip likely uses a different byte order.
# You previously reported good purple when we used a non-RGB order.
# Try: "RGB" (default), then "GRB", then "GBR".
ORDER = "RGB"


def pack(rgb):
    r, g, b = rgb
    if ORDER == "RGB":
        return (r, g, b)
    elif ORDER == "GRB":
        return (g, r, b)
    elif ORDER == "GBR":
        return (g, b, r)
    elif ORDER == "RBG":
        return (r, b, g)
    elif ORDER == "BRG":
        return (b, r, g)
    elif ORDER == "BGR":
        return (b, g, r)
    return (r, g, b)


# Move left/right (bounce) with varying speed.
# Speed pattern is a simple repeating transform of pi digits.
PI_DIGITS = "31415926535897932384"  # first 20 digits of pi (no decimal point)
_pi_i = 0

# Pick a nice purple background. (This is RGB before packing.)
PURPLE_RGB = (25, 0, 200)

off_i = 0
direction = 1
while True:
    strip.fill(pack(PURPLE_RGB))

    # Wider "low spot" with a gradient:
    # center is off, neighbors are dimmer purple.
    # Tune these multipliers (0..255) to change the softness/width.
    dip = [80, 20, 0, 20, 80]  # 5-wide: left..right
    half = len(dip) // 2
    for k, m in enumerate(dip):
        idx = (off_i + (k - half)) % NUM_LEDS
        r = (PURPLE_RGB[0] * m) // 255
        g = (PURPLE_RGB[1] * m) // 255
        b = (PURPLE_RGB[2] * m) // 255
        strip[idx] = pack((r, g, b))

    strip.write()

    # Bounce at the ends.
    if off_i <= 0:
        direction = 1
    elif off_i >= NUM_LEDS - 1:
        direction = -1
    off_i += direction

    # Vary the delay each step using pi digits.
    d = ord(PI_DIGITS[_pi_i]) - 48
    _pi_i = (_pi_i + 1) % len(PI_DIGITS)
    step_ms = 5 + d * d * 3  # ~60..285 ms per step (~3.5..16.5 Hz)
    time.sleep_ms(step_ms)
