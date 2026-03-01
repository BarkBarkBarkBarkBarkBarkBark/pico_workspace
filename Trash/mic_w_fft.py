
"""tests/mic_w_fft.py

Host-side (CPython) helper for validating the FFT + binning logic.

This is NOT intended to run on the Pico. It exists so you can sanity-check:
- FFT peak bin detection (e.g., 440 Hz tone)
- downsampling from N/2 bins to OUTPUT_BINS
- dB scaling

Usage:
  python3 tests/mic_w_fft.py
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import List, Sequence, Tuple


def read_dotenv(path: str = ".env") -> dict:
	"""Simple .env reader for local runs.

	Keeps this file dependency-free (no python-dotenv).
	"""

	out: dict = {}
	try:
		with open(path, "r", encoding="utf-8") as f:
			for line in f:
				line = line.strip()
				if not line or line.startswith("#"):
					continue
				if "=" not in line:
					continue
				k, v = line.split("=", 1)
				k = k.strip()
				v = v.strip()
				if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
					v = v[1:-1]
				if k:
					out[k] = v
	except FileNotFoundError:
		return {}
	return out


def load_wifi_secrets_for_reference() -> tuple[str | None, str | None]:
	"""Loads WIFI_SSID/WIFI_PASSWORD from .env or environment.

	Not required for the FFT demo, but kept here so your host-side tooling uses
	the same secret source as mic_light.py.
	"""

	env = read_dotenv(".env")
	ssid = env.get("WIFI_SSID") or os.getenv("WIFI_SSID")
	password = env.get("WIFI_PASSWORD") or os.getenv("WIFI_PASSWORD")
	return ssid, password


def hann_window(n: int) -> List[float]:
	if n <= 1:
		return [1.0] * n
	return [0.5 - 0.5 * math.cos((2.0 * math.pi * i) / (n - 1)) for i in range(n)]


def _bitrev_indices(n: int) -> List[int]:
	if n & (n - 1) != 0:
		raise ValueError("n must be power of 2")
	bits = (n.bit_length() - 1)
	out = [0] * n
	for i in range(n):
		x = i
		r = 0
		for _ in range(bits):
			r = (r << 1) | (x & 1)
			x >>= 1
		out[i] = r
	return out


@dataclass
class Radix2FFT:
	n: int

	def __post_init__(self) -> None:
		if self.n & (self.n - 1) != 0:
			raise ValueError("FFT size must be power of 2")
		self._br = _bitrev_indices(self.n)
		self._tw = self._build_twiddles(self.n)

	@staticmethod
	def _build_twiddles(n: int) -> List[Tuple[List[float], List[float]]]:
		tw: List[Tuple[List[float], List[float]]] = []
		size = 2
		while size <= n:
			half = size // 2
			wr = [0.0] * half
			wi = [0.0] * half
			for j in range(half):
				a = -2.0 * math.pi * j / size
				wr[j] = math.cos(a)
				wi[j] = math.sin(a)
			tw.append((wr, wi))
			size *= 2
		return tw

	def fft_real(self, x: Sequence[float]) -> Tuple[List[float], List[float]]:
		if len(x) != self.n:
			raise ValueError("len(x) must equal n")

		re = [0.0] * self.n
		im = [0.0] * self.n

		for i, v in enumerate(x):
			j = self._br[i]
			re[j] = float(v)
			im[j] = 0.0

		size = 2
		stage = 0
		while size <= self.n:
			half = size // 2
			wr, wi = self._tw[stage]
			for start in range(0, self.n, size):
				for j in range(half):
					idx1 = start + j
					idx2 = idx1 + half

					r2 = re[idx2]
					i2 = im[idx2]

					tr = wr[j] * r2 - wi[j] * i2
					ti = wr[j] * i2 + wi[j] * r2

					ur = re[idx1]
					ui = im[idx1]

					re[idx1] = ur + tr
					im[idx1] = ui + ti
					re[idx2] = ur - tr
					im[idx2] = ui - ti

			size *= 2
			stage += 1

		return re, im


def compute_fft_bins_db(
	samples: Sequence[float],
	*,
	sample_rate_hz: int,
	fft_size: int = 256,
	output_bins: int = 64,
	window: str = "hann",
	eps: float = 1e-7,
) -> List[float]:
	if len(samples) < fft_size:
		raise ValueError("Need at least fft_size samples")

	x = list(samples[-fft_size:])
	if window == "hann":
		w = hann_window(fft_size)
		x = [x[i] * w[i] for i in range(fft_size)]

	fft = Radix2FFT(fft_size)
	re, im = fft.fft_real(x)

	half_n = fft_size // 2
	group = max(1, half_n // output_bins)
	out: List[float] = []

	k = 0
	for _ in range(output_bins):
		acc = 0.0
		for _ in range(group):
			if k >= half_n:
				break
			mag = math.sqrt(re[k] * re[k] + im[k] * im[k])
			acc += mag
			k += 1
		if group > 1:
			acc /= group
		out.append(20.0 * math.log10(acc + eps))

	return out


def _sine_wave(freq_hz: float, *, sample_rate_hz: int, n: int) -> List[float]:
	return [math.sin(2.0 * math.pi * freq_hz * (i / sample_rate_hz)) for i in range(n)]


def _demo() -> None:
	sample_rate = 16_000
	fft_size = 256
	out_bins = 64

	tone_hz = 440.0
	x = _sine_wave(tone_hz, sample_rate_hz=sample_rate, n=fft_size)
	bins = compute_fft_bins_db(x, sample_rate_hz=sample_rate, fft_size=fft_size, output_bins=out_bins)

	peak_i = max(range(len(bins)), key=lambda i: bins[i])
	nyquist = sample_rate / 2
	peak_freq_approx = (peak_i + 0.5) * (nyquist / out_bins)

	print("tone_hz:", tone_hz)
	print("peak_bin:", peak_i)
	print("peak_freq_approx_hz:", round(peak_freq_approx, 1))
	print("peak_db:", round(bins[peak_i], 1))


if __name__ == "__main__":
	_demo()

