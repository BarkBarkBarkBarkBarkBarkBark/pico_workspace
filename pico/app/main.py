"""Application entrypoint.

This is where you orchestrate hardware + connectivity.
"""

from app.hardware_example_buzzer_leds import run_forever


def main() -> None:
    # Run the current demo (button drives GP15 + alternates GP12/GP13).
    # Set `use_pwm_output=True` if GP15 is a passive buzzer.
    run_forever(use_pwm_output=False)
