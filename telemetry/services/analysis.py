"""
Analysis helpers: per-sensor statistics, chart series and alert detection.
"""

from __future__ import annotations

import statistics
from datetime import timedelta

from django.conf import settings
from django.db.models import Avg, Count, Max, Min, Q, StdDev

from ..models import Alert, Flight, Sensor, TelemetryRecord, ThresholdRule


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
def sensor_statistics(flight: Flight) -> list[dict]:
    """Min / max / mean / std / count for every sensor that has records in the flight."""
    qs = (
        TelemetryRecord.objects.filter(flight=flight)
        .values("sensor_id", "sensor__name", "sensor__display_name", "sensor__unit")
        .annotate(
            count=Count("id"), min=Min("value"), max=Max("value"), mean=Avg("value"),
            std=StdDev("value"), first_time=Min("recorded_at"), last_time=Max("recorded_at"),
        )
        .order_by("sensor__name")
    )
    rows = []
    for r in qs:
        first_last = TelemetryRecord.objects.filter(flight=flight, sensor_id=r["sensor_id"]).order_by("recorded_at")
        rows.append({
            "sensor_id": r["sensor_id"],
            "name": r["sensor__name"],
            "label": r["sensor__display_name"] or r["sensor__name"],
            "unit": r["sensor__unit"],
            "count": r["count"],
            "min": r["min"], "max": r["max"], "mean": r["mean"], "std": r["std"] or 0.0,
            "first": first_last.first().value, "last": first_last.last().value,
            "first_time": r["first_time"], "last_time": r["last_time"],
        })
    return rows


def flight_overview(flight: Flight) -> dict:
    agg = TelemetryRecord.objects.filter(flight=flight).aggregate(
        records=Count("id"), sensors=Count("sensor", distinct=True),
        first=Min("recorded_at"), last=Max("recorded_at"),
    )
    alerts = flight.alerts.aggregate(
        total=Count("id"),
        critical=Count("id", filter=Q(severity="critical")),
        warning=Count("id", filter=Q(severity="warning")),
        info=Count("id", filter=Q(severity="info")),
    )
    return {**agg, "alerts": alerts}


# ---------------------------------------------------------------------------
# Chart series
# ---------------------------------------------------------------------------
def _downsample(points: list, max_points: int) -> list:
    """Keep every n-th point so that at most ``max_points`` remain (preserves the last point)."""
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    out = [points[int(i * step)] for i in range(max_points)]
    if out[-1] is not points[-1]:
        out.append(points[-1])
    return out


def sensor_series(flight: Flight, sensor: Sensor, relative: bool = False, start=None, end=None) -> dict:
    """
    Return a Chart.js-ready series: ``{"label": ..., "unit": ..., "data": [{"x": t, "y": v}, ...]}``.
    ``relative=True`` expresses x as seconds since the flight start (used for comparisons).
    """
    qs = TelemetryRecord.objects.filter(flight=flight, sensor=sensor).order_by("recorded_at")
    if start:
        qs = qs.filter(recorded_at__gte=start)
    if end:
        qs = qs.filter(recorded_at__lte=end)
    rows = list(qs.values_list("recorded_at", "value"))
    rows = _downsample(rows, settings.TELEMETRY_CHART_MAX_POINTS)
    origin = flight.start_time
    if relative:
        data = [{"x": round((t - origin).total_seconds(), 3), "y": v} for t, v in rows]
    else:
        data = [{"x": t.isoformat(), "y": v} for t, v in rows]
    return {"sensor_id": sensor.id, "label": sensor.display_name or sensor.name, "unit": sensor.unit, "data": data}


# ---------------------------------------------------------------------------
# Alert detection
# ---------------------------------------------------------------------------
GAP_FACTOR = 5          # a gap > 5x the median sample interval is reported
MIN_GAP_SECONDS = 2.0   # ...but never for gaps shorter than this
OUTLIER_Z = 4.0         # |z-score| above which a value is flagged
FLAT_MIN_COUNT = 20     # constant-signal detection needs at least this many samples


def run_alert_detection(flight: Flight, owner) -> int:
    """
    (Re)compute threshold and data-quality alerts for a flight.
    Alerts created at import time (missing data / duplicates) are preserved.
    Returns the number of alerts created.
    """
    Alert.objects.filter(flight=flight).exclude(
        alert_type__in=[Alert.AlertType.MISSING_DATA, Alert.AlertType.DUPLICATE]
    ).delete()

    rules = ThresholdRule.objects.filter(owner=owner, is_active=True).filter(
        Q(platform__isnull=True) | Q(platform=flight.platform)
    )
    rules_by_sensor: dict[str, list[ThresholdRule]] = {}
    for rule in rules:
        rules_by_sensor.setdefault(rule.sensor_name, []).append(rule)

    created = 0
    # Gaps are collected per (start, length) so that a gap shared by many sensors
    # (typical for wide CSV logs) produces one alert instead of one per sensor.
    gap_groups: dict[tuple, dict] = {}
    sensors = Sensor.objects.filter(records__flight=flight).distinct()
    for sensor in sensors:
        rows = list(
            TelemetryRecord.objects.filter(flight=flight, sensor=sensor)
            .order_by("recorded_at").values_list("id", "recorded_at", "value")
        )
        if not rows:
            continue
        values = [v for _, _, v in rows]

        # 1. Threshold rules --------------------------------------------------
        for rule in rules_by_sensor.get(sensor.name, []):
            violations = [
                (rid, t, v) for rid, t, v in rows
                if (rule.min_value is not None and v < rule.min_value)
                or (rule.max_value is not None and v > rule.max_value)
            ]
            if violations:
                rid, t, v = violations[0]
                bounds = []
                if rule.min_value is not None:
                    bounds.append(f"min {rule.min_value:g}")
                if rule.max_value is not None:
                    bounds.append(f"max {rule.max_value:g}")
                Alert.objects.create(
                    flight=flight, sensor=sensor, record_id=rid, rule=rule,
                    alert_type=Alert.AlertType.THRESHOLD, severity=rule.severity, occurred_at=t,
                    message=(f"{sensor.name} outside [{', '.join(bounds)}] {sensor.unit}: "
                             f"{len(violations)} sample(s), first value {v:.3g} at {t:%H:%M:%S}."),
                )
                created += 1

        # 2. Time gaps ----------------------------------------------------------
        if len(rows) > 2:
            intervals = [(rows[i][1] - rows[i - 1][1]).total_seconds() for i in range(1, len(rows))]
            median = statistics.median(intervals)
            threshold = max(median * GAP_FACTOR, MIN_GAP_SECONDS)
            for i, iv in enumerate(intervals, start=1):
                if iv > threshold:
                    key = (rows[i - 1][1].replace(microsecond=0), round(iv, 1))
                    g = gap_groups.setdefault(key, {"record_id": rows[i][0], "sensor": sensor, "names": [], "median": median})
                    g["names"].append(sensor.name)

        # 3. Constant signal ------------------------------------------------------
        if len(values) >= FLAT_MIN_COUNT and max(values) == min(values):
            Alert.objects.create(
                flight=flight, sensor=sensor, alert_type=Alert.AlertType.FLAT, severity="info",
                occurred_at=rows[0][1],
                message=f"{sensor.name} is constant ({values[0]:g}) over {len(values)} samples – sensor may be inactive.",
            )
            created += 1
            continue  # outlier check is meaningless for a flat signal

        # 4. Statistical outliers --------------------------------------------------
        if len(values) >= 10:
            mean = statistics.fmean(values)
            std = statistics.pstdev(values)
            if std > 0:
                outliers = [(rid, t, v) for rid, t, v in rows if abs(v - mean) / std > OUTLIER_Z]
                if outliers:
                    rid, t, v = max(outliers, key=lambda o: abs(o[2] - mean))
                    Alert.objects.create(
                        flight=flight, sensor=sensor, record_id=rid,
                        alert_type=Alert.AlertType.OUTLIER, severity="info", occurred_at=t,
                        message=(f"{sensor.name}: {len(outliers)} outlier(s) beyond {OUTLIER_Z:g}σ; "
                                 f"extreme value {v:.3g} at {t:%H:%M:%S} (mean {mean:.3g}, σ {std:.3g})."),
                    )
                    created += 1

    for (start, length), g in sorted(gap_groups.items()):
        names = g["names"]
        scope = f"{len(names)} sensors" if len(names) > 1 else names[0]
        Alert.objects.create(
            flight=flight, sensor=g["sensor"] if len(names) == 1 else None, record_id=g["record_id"],
            alert_type=Alert.AlertType.GAP, severity="warning", occurred_at=start,
            message=(f"Data gap of {length:.1f}s starting {start:%H:%M:%S} affecting {scope} "
                     f"(typical interval {g['median']:.2f}s)."),
        )
        created += 1
    return created


def flights_summary_for_user(user) -> dict:
    """Dashboard counters."""
    flights = Flight.objects.filter(platform__owner=user)
    return {
        "platforms": user.platforms.count(),
        "flights": flights.count(),
        "records": TelemetryRecord.objects.filter(flight__in=flights).count(),
        "alerts": Alert.objects.filter(flight__in=flights, is_acknowledged=False).count(),
        "flight_hours": sum(
            ((f.end_time - f.start_time).total_seconds() for f in flights if f.end_time), 0.0
        ) / 3600.0,
    }


def recent_flight_durations(user, limit: int = 10) -> list[dict]:
    """Data for the dashboard bar chart: duration (minutes) of the latest flights."""
    flights = Flight.objects.filter(platform__owner=user, end_time__isnull=False).select_related("platform")[:limit]
    return [
        {"label": f"{f.title}", "platform": f.platform.name,
         "minutes": round((f.end_time - f.start_time).total_seconds() / 60, 1)}
        for f in reversed(list(flights))
    ]
