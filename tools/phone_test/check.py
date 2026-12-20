"""Reads phone-test.txt from the 3DS test program and says whether motion, microphone and both cameras came through

The pretend phone sends accel 3, 4, 5 m/s2, gyro 10, 20, 30 deg/s, a 440 Hz tone, a red front picture and a test
pattern from the back camera. Usage: python3 -I check.py <phone-test.txt>
"""

import re
import sys
from pathlib import Path

NAMES = ("motion", "microphone", "front camera", "back camera")


def check(text):
    motion = re.findall(r"accel=(-?\d+),(-?\d+),(-?\d+) gyro=(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)", text)
    mic = re.findall(r"mic rms=(\d+) tone=(\d+) Hz", text)
    inner = re.findall(r"inner rgb=(\d+),(\d+),(\d+) detail=([\d.]+)", text)
    outer = re.findall(r"outer rgb=(\d+),(\d+),(\d+) detail=([\d.]+)", text)
    results = {}
    if motion:
        ax, ay, az, gx, gy, gz = (float(value) for value in motion[-1])
        results["motion"] = (
            all(abs(got - want) <= 6 for got, want in ((ax, 156), (ay, -208), (az, 261)))
            and all(abs(got - want) <= 1.5 for got, want in ((gx, -10), (gy, -30), (gz, 20))),
            f"accel {ax:.0f},{ay:.0f},{az:.0f} gyro {gx},{gy},{gz}",
        )
    if mic:
        rms, tone = (int(value) for value in mic[-1])
        results["microphone"] = (rms > 1000 and abs(tone - 440) <= 10, f"rms {rms} tone {tone} Hz")
    if inner:
        red, green, blue, _ = (float(value) for value in inner[-1])
        results["front camera"] = (red > 200 and green < 60 and blue < 60, f"rgb {red:.0f},{green:.0f},{blue:.0f}")
    if outer:
        red, green, blue, detail = (float(value) for value in outer[-1])
        results["back camera"] = (detail > 0.3, f"rgb {red:.0f},{green:.0f},{blue:.0f} detail {detail}")
    for name in NAMES:
        passed, seen = results.get(name, (False, "never reported"))
        print(f"{'PASS' if passed else 'FAIL'} {name}: {seen}")
    return all(results.get(name, (False,))[0] for name in NAMES)


if __name__ == "__main__":
    sys.exit(0 if check(Path(sys.argv[1]).read_text(encoding="utf-8")) else 1)
