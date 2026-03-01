"""Pico entrypoint.

Everything inside the `pico/` folder is intended to be copied to the Pico's
filesystem ("device root"). MicroPython will run `main.py` on boot.

Keep `main.py` tiny: delegate to `app/` so the project stays maintainable.
"""

from app.wifi import ensure_connected
from app.main import main


if __name__ == "__main__":
    # Bring up Wi-Fi early (if `app/secrets.py` exists).
    ensure_connected()
    main()
