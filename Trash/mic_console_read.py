"""mic_console_read.py — Minimal I2S mic reader (prints to REPL)

Goal
- Read raw I2S samples from the mic and print basic stats to the console.
- Helps debug wiring/soldering: detects "stuck" data (all 0 or all -1).

Run (MicroPico)
- Right click this file → "Run this file on Pico".

Pins (same as mic_light_mvp.py)
- GP10 = BCLK/SCK
- GP11 = WS/LRCLK  (RP2 requires WS = BCLK + 1)
- GP12 = SD (data from mic into Pico)

Notes
- Uses I2S.STEREO so we can see LEFT/RIGHT slot activity.
- Many MEMS I2S mics output on only one slot depending on the L/R pin.
"""

import time
from array import array

PIN_I2S_BCLK = 10
PIN_I2S_WS = 11
PIN_I2S_SD = 12
I2S_ID = 0

SAMPLE_RATE_HZ = 16_000
BITS_PER_SAMPLE = 32
SAMPLE_SHIFT_RIGHT = 8  # reduce to ~24-bit effective (common for 24-bit left-justified in 32-bit slots)
ENDIAN = "little"  # "little" is typical for MicroPython I2S buffers; try "big" if values look wrong

FRAMES_PER_READ = 128  # stereo frames (L+R) per read
IBUF_BYTES = 16 * 1024
PRINT_EVERY_MS = 500


def _fill_read(i2s, buf):
    mv = memoryview(buf)
    filled = 0
    while filled < len(buf):
        n = i2s.readinto(mv[filled:])
        if not n:
            continue
        filled += n
    return filled


def _decode_i32(b0, b1, b2, b3, endian=ENDIAN):
    if endian == "big":
        v = (b0 << 24) | (b1 << 16) | (b2 << 8) | b3
    else:
        v = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
    if v & 0x80000000:
        v -= 0x100000000
    return v


def _stats(values_i32, shift_right=SAMPLE_SHIFT_RIGHT):
    # values_i32: array('i')
    smin = 2147483647
    smax = -2147483648
    absmax = 0
    transitions = 0
    clip_lo = 0
    clip_hi = 0
    acc = 0
    acc2 = 0

    prev = 0
    has_prev = False

    # operate on shifted samples (more like actual audio range)
    for i in range(len(values_i32)):
        v = values_i32[i] >> shift_right
        acc += v
        acc2 += v * v
        if v == -8388608:
            clip_lo += 1
        elif v == 8388607:
            clip_hi += 1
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

    stuck = (transitions == 0) or (smin == smax)
    n = len(values_i32)
    mean = acc / n
    # AC RMS around mean (use float math; ok for occasional prints)
    import math

    rms = math.sqrt(max(0.0, (acc2 / n) - (mean * mean)))
    return (
        int(smin),
        int(smax),
        int(absmax),
        int(transitions),
        bool(stuck),
        int(clip_lo),
        int(clip_hi),
        float(mean),
        float(rms),
    )


def main():
    from machine import I2S, Pin

    if PIN_I2S_WS != PIN_I2S_BCLK + 1:
        raise ValueError("RP2 I2S requires WS=BCLK+1")

    i2s = I2S(
        I2S_ID,
        sck=Pin(PIN_I2S_BCLK),
        ws=Pin(PIN_I2S_WS),
        sd=Pin(PIN_I2S_SD),
        mode=I2S.RX,
        bits=BITS_PER_SAMPLE,
        format=I2S.STEREO,
        rate=SAMPLE_RATE_HZ,
        ibuf=IBUF_BYTES,
    )

    # Each stereo frame is 8 bytes (L32 + R32).
    read_bytes = FRAMES_PER_READ * 8
    buf = bytearray(read_bytes)
    left = array("i", [0] * FRAMES_PER_READ)
    right = array("i", [0] * FRAMES_PER_READ)

    last_print = time.ticks_ms()
    total_reads = 0

    print("I2S mic console reader started")
    print("Pins: BCLK=GP{}, WS=GP{}, SD=GP{}".format(PIN_I2S_BCLK, PIN_I2S_WS, PIN_I2S_SD))
    print("Rate: {} Hz, {}-bit, STEREO, frames/read: {}".format(SAMPLE_RATE_HZ, BITS_PER_SAMPLE, FRAMES_PER_READ))
    print("Decode: endian={} shift_right={}".format(ENDIAN, SAMPLE_SHIFT_RIGHT))

    while True:
        _fill_read(i2s, buf)
        total_reads += 1

        # Decode interleaved [L0][R0][L1][R1]...
        j = 0
        for i in range(FRAMES_PER_READ):
            left[i] = _decode_i32(buf[j], buf[j + 1], buf[j + 2], buf[j + 3])
            right[i] = _decode_i32(buf[j + 4], buf[j + 5], buf[j + 6], buf[j + 7])
            j += 8

        now = time.ticks_ms()
        if time.ticks_diff(now, last_print) >= PRINT_EVERY_MS:
            last_print = now

            lmin, lmax, labs, ltr, lstuck, lclip_lo, lclip_hi, lmean, lrms = _stats(left)
            rmin, rmax, rabs, rtr, rstuck, rclip_lo, rclip_hi, rmean, rrms = _stats(right)

            # Simple "which channel has more activity" heuristic
            chan = "L" if labs > rabs else ("R" if rabs > labs else "-")

            print("reads:{}  active:{}".format(total_reads, chan))
            print(
                "  L: min/max {:>9}/{:<9} absmax {:>9} trans {:>4} stuck:{} clip(-/+) {:>3}/{:<3}".format(
                    lmin, lmax, labs, ltr, lstuck, lclip_lo, lclip_hi
                )
            )
            print("     mean {:>9.1f}  rms(ac) {:>9.1f}".format(lmean, lrms))
            print(
                "  R: min/max {:>9}/{:<9} absmax {:>9} trans {:>4} stuck:{} clip(-/+) {:>3}/{:<3}".format(
                    rmin, rmax, rabs, rtr, rstuck, rclip_lo, rclip_hi
                )
            )
            print("     mean {:>9.1f}  rms(ac) {:>9.1f}".format(rmean, rrms))

            # Show the first stereo frame raw bytes occasionally.
            # If it's always 00..00, SD is stuck low. If it's always FF..FF, stuck high.
            print(
                "  raw[0]: L {}  R {}".format(
                    " ".join("{:02x}".format(b) for b in buf[0:4]),
                    " ".join("{:02x}".format(b) for b in buf[4:8]),
                )
            )

            if (lstuck and rstuck) and (labs <= 1 and rabs <= 1):
                print("  -> DATA LOOKS STUCK. Check SD continuity/short, VDD=3V3, common GND.")
            elif (lclip_lo + lclip_hi) > (FRAMES_PER_READ // 4):
                print("  -> LEFT looks heavily clipped. Try changing SAMPLE_SHIFT_RIGHT (e.g. 6, 8, 10) or ENDIAN='big'.")
            elif (rclip_lo + rclip_hi) > (FRAMES_PER_READ // 4):
                print("  -> RIGHT looks heavily clipped. Try changing SAMPLE_SHIFT_RIGHT (e.g. 6, 8, 10) or ENDIAN='big'.")


main()
