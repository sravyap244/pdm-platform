"""Lesson 7.3: why the PDF's FFT band on 1 Hz data is always 0, and why the EDGE must compute the bands.

A pump at 1450 rpm turns 24.2 times per second. Its 1x vibration is a 24.2 Hz wave.
Nyquist: sampling at f_s can only see frequencies up to f_s / 2. At 1 Hz that is 0.5 Hz.
  - the FFT of 1 Hz samples has NO bin near 24 Hz -> "sum of the band around 24 Hz" = 0, always
  - worse, the 24.2 Hz wave ALIASES: it shows up as a fake slow 0.2 Hz wobble in the 1 Hz data
The edge box reads the accelerometer at kHz, computes the band amplitudes there, and sends 2 numbers per
second (vib_1x, vib_2x: raw.v2, Lesson 4.6). The cloud never needs the raw kHz signal.
"""
import numpy as np


def band(x, fs, f0, width=2.0):
    """The PDF's band: sum of FFT amplitudes within +-2 Hz of f0."""
    spec = np.abs(np.fft.rfft(x - x.mean())) * 2 / len(x)
    freqs = np.fft.rfftfreq(len(x), d=1 / fs)
    mask = (freqs >= f0 - width) & (freqs <= f0 + width)
    return float(spec[mask].sum()), float(freqs.max())


rpm = 1450
f1x = rpm / 60
for amp in (1.0, 2.0):
    t_fast = np.arange(0, 60, 1 / 2000)                       # 60 s at 2 kHz (what the edge sees)
    sig = lambda t: amp * np.sin(2 * np.pi * f1x * t) + 0.3 * np.sin(2 * np.pi * 2 * f1x * t)  # noqa: E731
    edge, top_fast = band(sig(t_fast), 2000, f1x)
    t_slow = np.arange(0, 60, 1.0)                             # the same machine at 1 Hz (our telemetry)
    cloud, top_slow = band(sig(t_slow), 1, f1x)
    alias = abs(f1x - round(f1x))
    print(f"true 1x amplitude {amp:.1f} | edge at 2 kHz (sees up to {top_fast:.0f} Hz): band {edge:.2f}"
          f" | cloud FFT at 1 Hz (sees up to {top_slow:.1f} Hz): band {cloud:.2f}"
          f" | the wave aliases to a fake {alias:.2f} Hz wobble")
