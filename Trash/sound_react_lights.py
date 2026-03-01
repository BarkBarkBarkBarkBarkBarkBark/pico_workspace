from machine import I2S, Pin
import utime
import machine
from array import array
from micropython import const

# ----------- NeoPixel -----------
USE_LEDS   = True
DATA_PIN   = const(15)   # GP15 (physical header pin 20)
NUM_LEDS   = const(60)
MAX_BRIGHT = const(80)   # 0..255

# ----------- I2S -----------
I2S_ID   = const(0)
SCK_PIN  = const(10)     # GP10 (physical header pin 14)  I2S BCLK/SCK
WS_PIN   = const(11)     # GP11 (physical header pin 15)  I2S WS/LRCLK
SD_PIN   = const(12)     # GP12 (physical header pin 16)  I2S data in

RATE_HZ  = const(16000)
BITS     = const(16)
FORMAT   = I2S.MONO

# Bigger chunk => fewer wakeups (less overhead), but more latency
CHUNK_SAMPLES = const(512)
I2S_IBUF      = const(8 * 1024)

# ----------- Update / compute budget -----------
UPDATE_MS  = const(200)   # LED update period (bigger = less compute)
SUBSAMPLE  = const(8)    # 1=full, 2=half, 4=quarter, 8=eighth...

# ----------- Boot preview -----------
BOOT_LED_MS      = const(1000)  # quick LED sanity preview
BOOT_MIC_MS      = const(1000)  # quick mic meter preview
BOOT_STEP_MS     = const(25)
BOOT_MIC_DIV_SHIFT = const(10)  # sensitivity for boot meter (1024)

# ----------- Gating / scaling (shift-based for speed) -----------
NOISE_MARGIN = const(600)   # subtract this above noise floor
NOISE_SHIFT  = const(5)     # EMA strength: 5 => 1/32 update per tick
DIV_SHIFT    = const(9)     # sensitivity: bar_len = signal >> 9  (512)

# ----------- Optional: BOOTSEL hold-to-reset -----------
RESET_HOLD_MS = const(300)
try:
    import rp2
    HAVE_BOOTSEL = True
except ImportError:
    HAVE_BOOTSEL = False

# ----------- NeoPixel init -----------
np = None
OFF = (0, 0, 0)
ON  = (0, MAX_BRIGHT, 0)

if USE_LEDS:
    import neopixel
    data = Pin(DATA_PIN, Pin.OUT)
    data.value(0)
    utime.sleep_ms(50)
    np = neopixel.NeoPixel(data, NUM_LEDS)
    np.fill(OFF)
    np.write()

# ----------- I2S init -----------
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

buf = array("h", [0] * CHUNK_SAMPLES)

ticks_ms   = utime.ticks_ms
ticks_add  = utime.ticks_add
ticks_diff = utime.ticks_diff

next_update = ticks_add(ticks_ms(), UPDATE_MS)
noise_floor = 0
last_bar_len = 0
bootsel_t0 = None


def _set_bar(bar_len):
    global last_bar_len
    if np is None:
        return
    if bar_len < 0:
        bar_len = 0
    if bar_len > NUM_LEDS:
        bar_len = NUM_LEDS
    if bar_len == last_bar_len:
        return
    if bar_len > last_bar_len:
        for i in range(last_bar_len, bar_len):
            np[i] = ON
    else:
        for i in range(bar_len, last_bar_len):
            np[i] = OFF
    last_bar_len = bar_len
    np.write()


def _boot_preview():
    global last_bar_len

    # 1) LED chase for a second
    if np is not None:
        np.fill(OFF)
        np.write()
        start = ticks_ms()
        pos = 0
        while ticks_diff(ticks_ms(), start) < BOOT_LED_MS:
            np.fill(OFF)
            np[pos] = ON
            np.write()
            pos += 1
            if pos >= NUM_LEDS:
                pos = 0
            utime.sleep_ms(BOOT_STEP_MS)
        np.fill(OFF)
        np.write()

    # 2) Mic meter preview for a second (simple, no noise gating)
    end = ticks_add(ticks_ms(), BOOT_MIC_MS)
    next_tick = ticks_ms()
    last_bar_len = 0
    while ticks_diff(ticks_ms(), end) < 0:
        nbytes = i2s.readinto(buf)
        if not nbytes:
            continue

        now = ticks_ms()
        if ticks_diff(now, next_tick) < 0:
            continue
        next_tick = ticks_add(now, UPDATE_MS)

        n = nbytes >> 1
        if n > CHUNK_SAMPLES:
            n = CHUNK_SAMPLES

        b = buf
        abs_sum = 0
        ns = 0
        for i in range(0, n, SUBSAMPLE):
            v = b[i]
            if v < 0:
                v = -v
            abs_sum += v
            ns += 1

        if ns:
            avg_abs = abs_sum // ns
            _set_bar(avg_abs >> BOOT_MIC_DIV_SHIFT)

    if np is not None:
        np.fill(OFF)
        np.write()
    last_bar_len = 0

try:
    _boot_preview()
    while True:
        # Drain I2S continuously (readinto blocks until data available)
        nbytes = i2s.readinto(buf)
        if not nbytes:
            continue

        # BOOTSEL hold-to-reset (optional)
        if HAVE_BOOTSEL:
            if rp2.bootsel_button():
                if bootsel_t0 is None:
                    bootsel_t0 = ticks_ms()
                elif ticks_diff(ticks_ms(), bootsel_t0) >= RESET_HOLD_MS:
                    machine.reset()
            else:
                bootsel_t0 = None

        now = ticks_ms()
        if ticks_diff(now, next_update) < 0:
            continue
        next_update = ticks_add(now, UPDATE_MS)

        # Compute "volume" cheaply from latest chunk (subsampled avg abs)
        n = nbytes >> 1
        if n > CHUNK_SAMPLES:
            n = CHUNK_SAMPLES

        b = buf
        abs_sum = 0
        ns = 0

        for i in range(0, n, SUBSAMPLE):
            v = b[i]
            if v < 0:
                v = -v
            abs_sum += v
            ns += 1

        if ns == 0:
            continue

        avg_abs = abs_sum // ns

        # Noise floor EMA with shifts: noise += (x - noise)/32
        if noise_floor == 0:
            noise_floor = avg_abs
        else:
            noise_floor += (avg_abs - noise_floor) >> NOISE_SHIFT

        signal = avg_abs - noise_floor - NOISE_MARGIN
        if signal < 0:
            signal = 0

        bar_len = signal >> DIV_SHIFT
        if bar_len > NUM_LEDS:
            bar_len = NUM_LEDS

        # LED delta update only when needed
        _set_bar(bar_len)

except KeyboardInterrupt:
    pass
finally:
    try:
        i2s.deinit()
    except Exception:
        pass
    if np is not None:
        np.fill(OFF)
        np.write()