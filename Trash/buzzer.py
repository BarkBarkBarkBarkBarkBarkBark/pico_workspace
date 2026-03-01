from machine import Pin, PWM
import time

# Button controls a buzzer module on GP15.
# Typical 3-pin buzzer modules are labeled S/+/-:
# - S -> GP15 (physical pin 20)
# - + -> 3V3_OUT (physical pin 36)  (if it's quiet, you can try VBUS pin 40 *for power only*)
# - - -> GND (physical pin 18)
#
# IMPORTANT: Never connect 5V (VBUS) to a GPIO pin. If you power the module from VBUS,
# keep S connected only to the GPIO (3.3V logic) and share GND.

# If your module is a *passive buzzer*, it needs PWM (a tone).
# If your module is an *active buzzer*, it will beep with simple on/off.
TONE_HZ = 120


# Set True to print button readings and boot diagnostics.
DEBUG = True

# Button module signal pin (Pico 2 W header physical pin 19)
BUTTON_PIN = 14

# For 3-pin button modules labeled S/+/-:
# - If your module makes S go to GND when pressed, use active-low (pull-up).
# - If your module makes S go to 3V3 when pressed, use active-high (pull-down).
BUTTON_ACTIVE_LOW = True

BUZZER_PIN = 15  # GP15

# Optional: additional alternating outputs (useful for LEDs)
ALT_PIN_A = 12  # GP12
ALT_PIN_B = 13  # GP13
ALT_INTERVAL_MS = 250  # how often to swap A/B states while pressed
ALT_DUTY_U16 = 6000  # duty used when an output is "on" (match buzzer duty)

def boot_buzzer_self_test(pin_num: int) -> None:
    """Runs two quick tests:
    1) DC on/off (active buzzer test)
    2) PWM sweep (passive buzzer test)
    """
    if DEBUG:
        print('buzzer: boot self-test starting on GP{}'.format(pin_num))

    # Test 1: DC on/off (active buzzer modules will beep)
    buzzer_pin = Pin(pin_num, Pin.OUT)
    buzzer_pin.value(1)
    time.sleep_ms(150)
    buzzer_pin.value(0)
    time.sleep_ms(120)

    # Test 2: PWM sweep (passive buzzer modules will produce tones)
    pwm = PWM(Pin(pin_num, Pin.OUT))
    try:
        for hz in (110, 165, 220, 330):
            pwm.freq(hz)
            pwm.duty_u16(8000)
            time.sleep_ms(180)
        pwm.duty_u16(0)
        time.sleep_ms(80)
    finally:
        pwm.deinit()

    if DEBUG:
        print('buzzer: boot self-test done')


boot_buzzer_self_test(BUZZER_PIN)

# Runtime: use PWM tone while pressed (works for passive; often also works for active).
buzzer_pwm = PWM(Pin(BUZZER_PIN, Pin.OUT))
buzzer_pwm.freq(TONE_HZ)
buzzer_pwm.duty_u16(0)

# --- Alternating outputs setup (GP12/GP13) ---
alt_a_pwm = PWM(Pin(ALT_PIN_A, Pin.OUT))
alt_b_pwm = PWM(Pin(ALT_PIN_B, Pin.OUT))
alt_a_pwm.freq(TONE_HZ)
alt_b_pwm.freq(TONE_HZ)
alt_a_pwm.duty_u16(0)
alt_b_pwm.duty_u16(0)

# --- Button setup ---
button_pull = Pin.PULL_UP if BUTTON_ACTIVE_LOW else Pin.PULL_DOWN
button = Pin(BUTTON_PIN, Pin.IN, button_pull)

last = button.value()
stable = last
last_change_ms = time.ticks_ms()
DEBOUNCE_MS = 25

while True:
    now = button.value()
    if now != last:
        last = now
        last_change_ms = time.ticks_ms()

    if time.ticks_diff(time.ticks_ms(), last_change_ms) >= DEBOUNCE_MS:
        if stable != last:
            stable = last
            if DEBUG:
                pressed = (stable == 0) if BUTTON_ACTIVE_LOW else (stable == 1)
                print("button:", stable, "pressed:" if pressed else "released")

    pressed = (stable == 0) if BUTTON_ACTIVE_LOW else (stable == 1)
    buzzer_pwm.duty_u16(6000 if pressed else 0)

    # Alternate GP12/GP13 while pressed.
    if pressed:
        phase = (time.ticks_ms() // ALT_INTERVAL_MS) & 1
        alt_a_pwm.duty_u16(ALT_DUTY_U16 if phase == 0 else 0)
        alt_b_pwm.duty_u16(ALT_DUTY_U16 if phase == 1 else 0)
    else:
        alt_a_pwm.duty_u16(0)
        alt_b_pwm.duty_u16(0)

    time.sleep_ms(5)
