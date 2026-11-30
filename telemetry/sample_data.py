"""
Synthetic telemetry generator used by ``manage.py seed_demo`` and by the tests.

It produces a wide-format CSV (``timestamp,altitude,...``) that imitates a
realistic flight profile: take-off, cruise with gentle manoeuvres, descent
and landing, with a slowly draining battery and some sensor noise.
"""

from __future__ import annotations

import io
import math
import random
from datetime import datetime, timedelta

PROFILES = {
    "multirotor": dict(cruise_alt=60.0, climb_rate=2.5, cruise_speed=8.0, voltage=16.8, cells=4, current=18.0),
    "fixed_wing": dict(cruise_alt=250.0, climb_rate=4.0, cruise_speed=22.0, voltage=25.2, cells=6, current=12.0),
    "helicopter": dict(cruise_alt=120.0, climb_rate=3.0, cruise_speed=15.0, voltage=22.2, cells=6, current=25.0),
    "vtol": dict(cruise_alt=180.0, climb_rate=3.5, cruise_speed=18.0, voltage=25.2, cells=6, current=15.0),
}


def generate_flight_csv(
    start: datetime, duration_s: int = 600, rate_hz: float = 2.0, profile: str = "multirotor",
    seed: int | None = None, inject_anomalies: bool = False,
) -> str:
    rng = random.Random(seed)
    p = PROFILES.get(profile, PROFILES["multirotor"])
    n = int(duration_s * rate_hz)
    dt = 1.0 / rate_hz
    climb_t = p["cruise_alt"] / p["climb_rate"]
    descent_t = climb_t * 1.2
    cruise_end = duration_s - descent_t

    lat0, lon0 = 39.75 + rng.uniform(-0.5, 0.5), 37.01 + rng.uniform(-0.5, 0.5)  # around Sivas, TR
    heading = rng.uniform(0, 360)
    capacity_mah = 5200 if profile == "multirotor" else 10000
    used_mah = 0.0

    buf = io.StringIO()
    buf.write("timestamp,altitude,ground_speed,vertical_speed,heading,battery_voltage,battery_current,"
              "battery_remaining,gps_latitude,gps_longitude,gps_satellites,temperature,roll,pitch\n")
    x = y = 0.0
    for i in range(n):
        t = i * dt
        if t < climb_t:
            alt = p["climb_rate"] * t
            vs = p["climb_rate"]
            spd = p["cruise_speed"] * min(1.0, t / climb_t)
        elif t < cruise_end:
            alt = p["cruise_alt"] + 4.0 * math.sin(t / 25.0) + rng.gauss(0, 0.4)
            vs = 4.0 / 25.0 * math.cos(t / 25.0)
            spd = p["cruise_speed"] + 2.0 * math.sin(t / 40.0)
        else:
            rem = max(0.0, duration_s - t)
            alt = p["cruise_alt"] * rem / descent_t
            vs = -p["cruise_alt"] / descent_t
            spd = p["cruise_speed"] * max(0.1, rem / descent_t)
        alt = max(0.0, alt)
        if climb_t < t < cruise_end:
            heading = (heading + 0.4 * math.sin(t / 30.0)) % 360
        x += spd * math.cos(math.radians(heading)) * dt
        y += spd * math.sin(math.radians(heading)) * dt
        current = p["current"] * (1.3 if vs > 0.5 else 1.0) * (0.6 if vs < -0.5 else 1.0) + rng.gauss(0, 0.8)
        used_mah += current * dt / 3.6
        remaining = max(0.0, 100.0 - 100.0 * used_mah / capacity_mah)
        voltage = p["voltage"] - (p["voltage"] - 3.3 * p["cells"]) * (1 - remaining / 100.0) - 0.02 * current + rng.gauss(0, 0.03)
        temp = 22.0 + 6.0 * (1 - remaining / 100.0) + rng.gauss(0, 0.2)
        roll = 6.0 * math.sin(t / 10.0) + rng.gauss(0, 0.8) if climb_t < t < cruise_end else rng.gauss(0, 0.5)
        pitch = 4.0 if t < climb_t else (-5.0 if t > cruise_end else rng.gauss(0, 0.6))
        sats = 12 + (1 if rng.random() < 0.3 else 0)

        if inject_anomalies:
            if 0.45 * n < i < 0.45 * n + 4:
                voltage -= 2.5           # voltage sag -> threshold alert
            if i == int(0.6 * n):
                alt += 400.0             # single outlier spike
            if 0.7 * n < i < 0.7 * n + int(15 * rate_hz):
                continue                 # 15-second gap in the log

        ts = start + timedelta(seconds=t)
        buf.write(f"{ts.isoformat()},{alt:.2f},{spd:.2f},{vs:.2f},{heading:.1f},{voltage:.2f},{current:.2f},"
                  f"{remaining:.1f},{lat0 + y / 111320:.7f},{lon0 + x / (111320 * math.cos(math.radians(lat0))):.7f},"
                  f"{sats},{temp:.1f},{roll:.2f},{pitch:.2f}\n")
    return buf.getvalue()
