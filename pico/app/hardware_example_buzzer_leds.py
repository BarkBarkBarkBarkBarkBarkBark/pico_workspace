"""Hardware example: button → output on GP15 + alternating GP12/GP13.

Import-safe: nothing runs at import time.

REFS:
- machine_context/pico_2_w-pins.yaml
- machine_context/inventory.yaml
- machine_context/37-in-1_Sensors_and_Actuators.yaml

Defaults (current demo pins):
- BUTTON=GP14 (active-low, internal pull-up)
- OUTPUT=GP15
- ALT_A=GP12
- ALT_B=GP13

WIRING (WIRING1 examples):
- WIRING1 NET BTN_S: PICO:GP14@H19 <-> MOD:Button.S ; DIR=IN ; MODE=GPIO ; PULL=UP_INT ; ACTIVE=LOW
- WIRING1 NET OUT: PICO:GP15@H20 -- R1(330ohm) -- PART:LED1.A ; DIR=OUT ; MODE=GPIO
- WIRING1 NET GND: PART:LED1.K -> PICO:GND@H18
"""

from machine import PWM, Pin
import time


DEFAULT_BUTTON_PIN = 14
DEFAULT_OUTPUT_PIN = 15
DEFAULT_ALT_PIN_A = 12
DEFAULT_ALT_PIN_B = 13


def run_forever(
    *,
    button_pin=DEFAULT_BUTTON_PIN,
    button_active_low=True,
    output_pin=DEFAULT_OUTPUT_PIN,
    use_pwm_output=True,
    output_hz=1000,
    output_duty_u16=6000,
    alt_pin_a=DEFAULT_ALT_PIN_A,
    alt_pin_b=DEFAULT_ALT_PIN_B,
    alt_enabled=True,
    alt_interval_ms=250,
    debug=False,
    debounce_ms=25,
    sleep_ms=5,
):
    """Run the demo loop.

    - If `use_pwm_output=True`, OUTPUT is driven by PWM (good for a passive buzzer).
    - If `use_pwm_output=False`, OUTPUT is a plain digital output (good for an LED).
    """

    pull = Pin.PULL_UP if button_active_low else Pin.PULL_DOWN
    button = Pin(button_pin, Pin.IN, pull)

    if use_pwm_output:
        out_pwm = PWM(Pin(output_pin, Pin.OUT))
        out_pwm.freq(output_hz)
        out_pwm.duty_u16(0)
        out_pin = None
    else:
        out_pin = Pin(output_pin, Pin.OUT)
        out_pin.value(0)
        out_pwm = None

    if alt_enabled:
        alt_a = PWM(Pin(alt_pin_a, Pin.OUT))
        alt_b = PWM(Pin(alt_pin_b, Pin.OUT))
        alt_a.freq(output_hz)
        alt_b.freq(output_hz)
        alt_a.duty_u16(0)
        alt_b.duty_u16(0)
    else:
        alt_a = None
        alt_b = None

    last = button.value()
    stable = last
    last_change_ms = time.ticks_ms()

    try:
        while True:
            now = button.value()
            if now != last:
                last = now
                last_change_ms = time.ticks_ms()

            if time.ticks_diff(time.ticks_ms(), last_change_ms) >= debounce_ms:
                if stable != last:
                    stable = last
                    if debug:
                        pressed = (stable == 0) if button_active_low else (stable == 1)
                        print("button:", stable, "pressed" if pressed else "released")

            pressed = (stable == 0) if button_active_low else (stable == 1)

            if out_pwm is not None:
                out_pwm.duty_u16(output_duty_u16 if pressed else 0)
            else:
                assert out_pin is not None
                out_pin.value(1 if pressed else 0)

            if alt_enabled and alt_a is not None and alt_b is not None:
                if pressed:
                    phase = (time.ticks_ms() // alt_interval_ms) & 1
                    alt_a.duty_u16(output_duty_u16 if phase == 0 else 0)
                    alt_b.duty_u16(output_duty_u16 if phase == 1 else 0)
                else:
                    alt_a.duty_u16(0)
                    alt_b.duty_u16(0)

            time.sleep_ms(sleep_ms)
    finally:
        if out_pwm is not None:
            out_pwm.deinit()
        if alt_a is not None:
            alt_a.deinit()
        if alt_b is not None:
            alt_b.deinit()
