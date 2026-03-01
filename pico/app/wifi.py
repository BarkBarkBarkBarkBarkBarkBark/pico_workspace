"""Wi-Fi helpers for Pico W / Pico 2 W (MicroPython).

Design goals:
- safe to import even if `network` isn't available (non-W boards)
- no hard dependency on credentials existing
- simple, reusable API for future projects
"""

from __future__ import annotations

import time
from typing import Optional


def _load_secrets() -> tuple[Optional[str], Optional[str]]:
    try:
        from app import secrets  # type: ignore

        ssid = getattr(secrets, "WIFI_SSID", None)
        password = getattr(secrets, "WIFI_PASSWORD", None)
        return ssid, password
    except Exception:
        return None, None


def connect(ssid: str, password: str, *, timeout_s: float = 15.0) -> bool:
    """Connect to Wi-Fi. Returns True if connected (or becomes connected)."""
    try:
        import network  # type: ignore
    except Exception:
        return False

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)

    if wlan.isconnected():
        return True

    wlan.connect(ssid, password)

    deadline = time.ticks_add(time.ticks_ms(), int(timeout_s * 1000))
    while not wlan.isconnected() and time.ticks_diff(deadline, time.ticks_ms()) > 0:
        time.sleep_ms(100)

    return wlan.isconnected()


def ensure_connected(*, timeout_s: float = 15.0) -> bool:
    """Connect using `app/secrets.py` if present; otherwise no-op."""
    ssid, password = _load_secrets()
    if not ssid or not password:
        return False
    return connect(ssid, password, timeout_s=timeout_s)


def ip_address() -> Optional[str]:
    """Return the station interface IPv4 address if connected."""
    try:
        import network  # type: ignore
    except Exception:
        return None

    wlan = network.WLAN(network.STA_IF)
    if not wlan.active() or not wlan.isconnected():
        return None

    ifconfig = wlan.ifconfig()
    return ifconfig[0] if ifconfig else None
