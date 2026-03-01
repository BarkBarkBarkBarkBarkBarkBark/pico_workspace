from machine import I2S, Pin
import utime
from array import array
from micropython import const
import neopixel

# ---------------- Config ----------------
DATA_PIN = const(15)
NUM_LEDS = const(60)

I2S_ID  = const(0)
SCK_PIN = const(10)
WS_PIN  = const(11)
SD_PIN  = const(12)

RATE_HZ = const(16000)

# DEBUG: use STEREO so we can see which channel actually has signal
BITS    = const(32)
FORMAT  = I2S.STEREO

# In STEREO, buffer holds interleaved L,R 32-bit words
FRAMES          = const(256)          # L+R pairs per read
WORDS_PER_FRAME = const(2)
BUF_WORDS       = const(FRAMES * WORDS_PER_FRAME)

I2S_IBUF = const(16 * 1024)

UPDATE_MS = const(40)
SUBSAMPLE = const(8)   # sample every N frames for compute savings

# INMP441 commonly: 24-bit data in the high bits of a 32-bit word
SHIFT_BITS = const(8)

# Indicator scaling: bigger => dimmer indicator
IND_SHIFT = const(10)  # peak >> 10 -> 0..255-ish

# Rainbow scaling
MAX_V            = const(140)
PEAK_DECAY_SHIFT = const(4)

# Noise floor (EMA) + margin
NOISE_SHIFT  = const(5)
NOISE_MARGIN = const(600)
# ----------------------------------------


def read_levels_stereo(i2s, buf):
    """
    Read interleaved L,R 32-bit words.
    Returns:
      level_L, peak_L, level_R, peak_R
    """
    nbytes = i2s.readinto(buf)
    if not nbytes:
        return 0, 0, 0, 0

    words = nbytes // 4  # 4 bytes per 32-bit word
    if words > BUF_WORDS:
        words = BUF_WORDS
    # Ensure even word count (pairs)
    words &= ~1
    if words <= 1:
        return 0, 0, 0, 0

    b = buf
    sum_L = 0
    sum_R = 0
    peak_L = 0
    peak_R = 0
    cnt = 0

    # Step in frames; each frame is 2 words: L, R
    step_words = (SUBSAMPLE * 2)
    if step_words < 2:
        step_words = 2

    for i in range(0, words - 1, step_words):
        l = b[i] >> SHIFT_BITS
        r = b[i + 1] >> SHIFT_BITS

        if l < 0:
            l = -l
        if r < 0:
            r = -r

        sum_L += l
        sum_R += r

        if l > peak_L:
            peak_L = l
        if r > peak_R:
            peak_R = r

        cnt += 1

    if cnt == 0:
        return 0, 0, 0, 0

    return (sum_L // cnt), peak_L, (sum_R // cnt), peak_R


def hsv_to_rgb(h, s, v):
    if s == 0:
        return v, v, v

    region = h // 43
    remainder = (h - region * 43) * 6

    p = (v * (255 - s)) >> 8
    q = (v * (255 - ((s * remainder) >> 8))) >> 8
    t = (v * (255 - ((s * (255 - remainder)) >> 8))) >> 8

    if region == 0:
        return v, t, p
    if region == 1:
        return q, v, p
    if region == 2:
        return p, v, t
    if region == 3:
        return p, q, v
    if region == 4:
        return t, p, v
    return v, p, q


def level_to_rgb(level, peak_level):
    if peak_level < 1:
        peak_level = 1

    norm = (level << 8) // peak_level
    if norm > 255:
        norm = 255

    h = norm
    s = 255
    v = (norm * MAX_V) >> 8
    if v > MAX_V:
        v = MAX_V

    return hsv_to_rgb(h, s, v)


def clamp_u8(x):
    if x < 0:
        return 0
    if x > 255:
        return 255
    return x


# ----------- Setup -----------
np = neopixel.NeoPixel(Pin(DATA_PIN, Pin.OUT), NUM_LEDS)
np.fill((0, 0, 0))
np.write()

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

# 32-bit signed buffer
buf = array("l", [0] * BUF_WORDS)

next_update = utime.ticks_add(utime.ticks_ms(), UPDATE_MS)

# Separate noise floors per channel
noise_L = 0
noise_R = 0

peak_level = 1

try:
    while True:
        lvl_L, pk_L, lvl_R, pk_R = read_levels_stereo(i2s, buf)

        # Update channel noise floors (EMA)
        if noise_L == 0:
            noise_L = lvl_L
        else:
            noise_L += (lvl_L - noise_L) >> NOISE_SHIFT

        if noise_R == 0:
            noise_R = lvl_R
        else:
            noise_R += (lvl_R - noise_R) >> NOISE_SHIFT

        sig_L = lvl_L - noise_L - NOISE_MARGIN
        sig_R = lvl_R - noise_R - NOISE_MARGIN
        if sig_L < 0:
            sig_L = 0
        if sig_R < 0:
            sig_R = 0

        now = utime.ticks_ms()
        if utime.ticks_diff(now, next_update) < 0:
            continue
        next_update = utime.ticks_add(now, UPDATE_MS)

        # Indicator LEDs
        ind_L = clamp_u8(pk_L >> IND_SHIFT)
        ind_R = clamp_u8(pk_R >> IND_SHIFT)
        # LED[0]=left activity (red), LED[1]=right activity (blue)
        np[0] = (ind_L, 0, 0)
        np[1] = (0, 0, ind_R)

        # Drive color from the louder channel’s gated signal
        signal = sig_L if sig_L >= sig_R else sig_R

        peak_level -= peak_level >> PEAK_DECAY_SHIFT
        if signal > peak_level:
            peak_level = signal

        rgb = (0, 0, 0) if signal == 0 else level_to_rgb(signal, peak_level)

        # Fill the strip but keep [0],[1] as indicators
        np.fill(rgb)
        np[0] = (ind_L, 0, 0)
        np[1] = (0, 0, ind_R)
        np.write()

except KeyboardInterrupt:
    pass
finally:
    try:
        i2s.deinit()
    except Exception:
        pass
    np.fill((0, 0, 0))
    np.write()