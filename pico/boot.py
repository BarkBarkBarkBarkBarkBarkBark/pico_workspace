"""Optional early-boot configuration.

MicroPython runs `boot.py` before `main.py`.

Keep this minimal to avoid making the device "hard to recover".
"""

# If you later want Wi-Fi to come up as early as possible, you can call
# app.wifi.ensure_connected() here.
