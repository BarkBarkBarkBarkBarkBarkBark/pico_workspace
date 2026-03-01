"""Minimal I2S mic level monitor (INMP441).

Wiring (Pico 2 W 40-pin header):
- Mic VDD  -> 3V3_OUT (pin 36)
- Mic GND  -> any GND (e.g., pin 38)
- Mic SCK  -> GP10 (header pin 14)  [BCLK]
- Mic WS   -> GP11 (header pin 15)  [LRCLK/WS]
- Mic SD   -> GP12 (header pin 16)  [DATA]

Notes:
- Avoid GP22 unless you know it's free (used by onboard WiFi/BT on Pico 2 W).
"""

from machine import I2S, Pin
import utime
from array import array
from micropython import const

import math
import sys

# --- I2S (INMP441) ---
I2S_ID  = const(0)
SCK_PIN = const(10)  # BCLK
WS_PIN  = const(11)  # LRCLK / WS
SD_PIN  = const(12)  # DATA

RATE_HZ = const(16000)
BITS    = const(32)
FORMAT  = I2S.STEREO

FRAMES = const(128)                 # L+R pairs per read
BUF_WORDS = const(FRAMES * 2)       # interleaved L,R words
I2S_IBUF = const(16 * 1024)

UPDATE_MS  = const(1000)
SUBSAMPLE  = const(8)               # sample every N frames
SHIFT_BITS = const(8)               # 24-bit audio in 32-bit slot

# After SHIFT_BITS, samples are ~24-bit signed magnitude.
MAX_24BIT = const(0x7FFFFF)         # 2^23 - 1

def clamp_u8(x):
    if x < 0:
        return 0
    if x > 255:
        return 255
    return x


def peak_to_dbfs(peak):
    # dBFS relative to full-scale 24-bit.
    # Returns a float (e.g., -inf..0).
    if peak <= 0:
        return float("-inf")
    # Clamp to avoid log(>1) if something odd happens.
    if peak > MAX_24BIT:
        peak = MAX_24BIT
    return 20.0 * math.log10(peak / MAX_24BIT)


def render_bar(dbfs, width=40):
    # Map [-60dBFS..0dBFS] -> [0..width]
    if dbfs == float("-inf"):
        filled = 0
    else:
        if dbfs < -60.0:
            dbfs = -60.0
        if dbfs > 0.0:
            dbfs = 0.0
        filled = int((dbfs + 60.0) * width / 60.0)
    if filled < 0:
        filled = 0
    if filled > width:
        filled = width
    return "#" * filled + "." * (width - filled)

def read_peaks(i2s, buf):
    """Read and return (peak_left, peak_right) in abs units."""
    nbytes = i2s.readinto(buf)
    if not nbytes:
        return 0, 0

    words = nbytes // 4
    if words > BUF_WORDS:
        words = BUF_WORDS
    words &= ~1
    if words < 2:
        return 0, 0

    peak_l = 0
    peak_r = 0
    step_words = SUBSAMPLE * 2
    if step_words < 2:
        step_words = 2

    for i in range(0, words - 1, step_words):
        l = buf[i] >> SHIFT_BITS
        r = buf[i + 1] >> SHIFT_BITS
        if l < 0:
            l = -l
        if r < 0:
            r = -r
        if l > peak_l:
            peak_l = l
        if r > peak_r:
            peak_r = r

    return peak_l, peak_r

# --- setup ---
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

buf = array("l", [0] * BUF_WORDS)   # signed 32-bit words

next_update = utime.ticks_add(utime.ticks_ms(), UPDATE_MS)

sys.stdout.write("Mic level monitor (peaks + dBFS). Ctrl+C to stop.\n")
sys.stdout.write(
    "Pins: SCK(BCLK)=%d WS(LRCLK)=%d SD(DATA)=%d | rate=%dHz bits=%d format=%s\n"
    % (SCK_PIN, WS_PIN, SD_PIN, RATE_HZ, BITS, "STEREO" if FORMAT == I2S.STEREO else str(FORMAT))
)

try:
    while True:
        peak_l, peak_r = read_peaks(i2s, buf)

        now = utime.ticks_ms()
        if utime.ticks_diff(now, next_update) < 0:
            utime.sleep_ms(5)
            continue
        next_update = utime.ticks_add(now, UPDATE_MS)

        db_l = peak_to_dbfs(peak_l)
        db_r = peak_to_dbfs(peak_r)

        # Render a combined bar using the louder channel.
        loud_db = db_l if db_l > db_r else db_r
        bar = render_bar(loud_db, width=40)

        # New line each update (plays nicer with REPLs than a \r redraw).
        if db_l == float("-inf"):
            db_l_s = " -inf"
        else:
            db_l_s = "%5.1f" % db_l
        if db_r == float("-inf"):
            db_r_s = " -inf"
        else:
            db_r_s = "%5.1f" % db_r

        sys.stdout.write(
            "L:%8d (%s dBFS)  R:%8d (%s dBFS)  [%s]\n"
            % (peak_l, db_l_s, peak_r, db_r_s, bar)
        )
        try:
            sys.stdout.flush()
        except Exception:
            pass

except KeyboardInterrupt:
    pass
finally:
    try:
        i2s.deinit()
    except Exception:
        pass
    sys.stdout.write("\nStopped.\n")