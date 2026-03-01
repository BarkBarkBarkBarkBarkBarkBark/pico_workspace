"""
Dead-simple I2S mic volume monitor (prints level) + optional NeoPixel bar.

Optimizations vs original:
- No per-frame list allocations for LEDs (no hex array, no rgb conversion)
- Only updates LED indices that changed since last frame (delta update)
- Hot-path locals for faster inner loop
- Uses next_print ticks scheduling (less drift)
- Cleans up I2S on Ctrl+C
"""

from machine import I2S, Pin
import utime
from array import array
from micropython import const

import machine

try:
    import rp2
    HAVE_BOOTSEL = True
except ImportError:
    HAVE_BOOTSEL = False

RESET_HOLD_MS = 300  # press+hold this long to reset
bootsel_t0 = None

# ---------- User config ----------
USE_LEDS       = True
DATA_PIN       = const(15)
NUM_LEDS       = const(60)
MAX_BRIGHT     = const(80)     # 0..255

I2S_ID         = const(0)
SCK_PIN        = const(10)
WS_PIN         = const(11)
SD_PIN         = const(12)

RATE_HZ        = const(16000)
BITS           = const(16)
FORMAT         = I2S.MONO

CHUNK_SAMPLES  = const(256)
I2S_IBUF       = const(4 * 1024)

PRINT_INTERVAL_MS = const(200)

DIV            = const(500)
NOISE_ALPHA_NUM = const(1)
NOISE_ALPHA_DEN = const(50)
NOISE_MARGIN   = const(1000)
# -------------------------------

# Optional NeoPixel
np = None
OFF = (0, 0, 0)
ON  = (0, MAX_BRIGHT, 0)

if USE_LEDS:
    try:
        import neopixel
        data = Pin(DATA_PIN, Pin.OUT)
        data.value(0)
        utime.sleep_ms(50)
        np = neopixel.NeoPixel(data, NUM_LEDS)
        np.fill(OFF)
        np.write()
    except Exception as e:
        print("NeoPixel disabled:", repr(e))
        np = None

print("I2S_Mic: starting")

try:
    i2s = I2S(
        I2S_ID,
        sck=Pin(SCK_PIN),
        ws=Pin(WS_PIN),
        sd=Pin(SD_PIN),
        mode=I2S.RX,
        bits=BITS,
        format=FORMAT,
        rate=RATE_HZ,
        ibuf=I2S_IBUF,
    )
except Exception as e:
    print("I2S_Mic: I2S init failed:", repr(e))
    raise

print("I2S_Mic: I2S init ok:",
      "id=", I2S_ID,
      "sck=GP" + str(SCK_PIN),
      "ws=GP" + str(WS_PIN),
      "sd=GP" + str(SD_PIN),
      "rate=", RATE_HZ,
      "bits=", BITS,
      "ibuf=", I2S_IBUF,
      "chunk=", CHUNK_SAMPLES)

# 16-bit signed samples
buf = array("h", [0] * CHUNK_SAMPLES)

# State
noise_floor = 0
last_bar_len = 0

ticks_ms = utime.ticks_ms
ticks_add = utime.ticks_add
ticks_diff = utime.ticks_diff

next_print = ticks_add(ticks_ms(), PRINT_INTERVAL_MS)

try:
    while True:
        # --- BOOTSEL hold-to-reset ---
        if HAVE_BOOTSEL:
            if rp2.bootsel_button():  # True while BOOTSEL is pressed
                if bootsel_t0 is None:
                    bootsel_t0 = ticks_ms()
                elif ticks_diff(ticks_ms(), bootsel_t0) >= RESET_HOLD_MS:
                    machine.reset()
            else:
                bootsel_t0 = None
        nbytes = i2s.readinto(buf)  # blocks
        if not nbytes:
            continue

        # samples read (2 bytes per 16-bit sample)
        n = nbytes >> 1
        if n > CHUNK_SAMPLES:
            n = CHUNK_SAMPLES

        # Hot locals
        b = buf
        abs_sum = 0
        abs_max = 0

        for i in range(n):
            v = b[i]
            if v < 0:
                v = -v
            abs_sum += v
            if v > abs_max:
                abs_max = v

        avg_abs = abs_sum // n

        # EMA noise floor
        if noise_floor == 0:
            noise_floor = avg_abs
        else:
            noise_floor = (
                (noise_floor * (NOISE_ALPHA_DEN - NOISE_ALPHA_NUM)) +
                (avg_abs * NOISE_ALPHA_NUM)
            ) // NOISE_ALPHA_DEN

        now = ticks_ms()
        if ticks_diff(now, next_print) >= 0:
            next_print = ticks_add(now, PRINT_INTERVAL_MS)

            level = (avg_abs + abs_max) >> 1  # //2
            signal = level - noise_floor - NOISE_MARGIN
            if signal < 0:
                signal = 0

            scaled = signal // DIV
            if scaled > NUM_LEDS:
                bar_len = NUM_LEDS
            else:
                bar_len = scaled

            # LED delta update only
            if np is not None:
                if bar_len > last_bar_len:
                    for i in range(last_bar_len, bar_len):
                        np[i] = ON
                elif bar_len < last_bar_len:
                    for i in range(bar_len, last_bar_len):
                        np[i] = OFF
                last_bar_len = bar_len
                np.write()

            bar = "#" * bar_len
            print("avg_abs=", avg_abs,
                  "peak_abs=", abs_max,
                  "level=", level,
                  "noise=", noise_floor,
                  "signal=", signal,
                  "scaled=", scaled,
                  "|" + bar)

except KeyboardInterrupt:
    print("I2S_Mic: stopped")

finally:
    try:
        i2s.deinit()
    except Exception:
        pass
    if np is not None:
        np.fill(OFF)
        np.write()