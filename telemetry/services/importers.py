"""
Telemetry file importers.

Two input formats are supported:

* **CSV (wide format)** – one timestamp column followed by one numeric column
  per sensor, e.g. ``timestamp,altitude,airspeed,battery_voltage``. This is the
  format produced by ``ulog2csv`` (PX4), most ground-control software and
  spreadsheets.
* **PX4 ULog (.ulg)** – the binary flight log written by the PX4 autopilot and
  downloadable from https://review.px4.io. Selected topics are mapped to the
  common sensor structure (see ``ULOG_FIELD_MAP``).

Every importer returns an :class:`ImportResult` that is persisted as a
``TelemetryImport`` row by the caller, so users can review what was accepted
and what was rejected.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Alert, Flight, Sensor, TelemetryRecord


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------
@dataclass
class ImportResult:
    total_rows: int = 0
    accepted_records: int = 0
    rejected_rows: int = 0
    missing_values: int = 0
    duplicate_timestamps: int = 0
    sensors_created: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    first_time: datetime | None = None
    last_time: datetime | None = None

    def log(self, msg: str) -> None:
        if len(self.messages) < 200:  # keep the log readable
            self.messages.append(msg)

    @property
    def status(self) -> str:
        if self.accepted_records == 0:
            return "failed"
        if self.rejected_rows or self.missing_values or self.duplicate_timestamps:
            return "partial"
        return "success"

    @property
    def log_text(self) -> str:
        return "\n".join(self.messages)


class ImportError_(Exception):
    """Raised when a file cannot be imported at all."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
TIME_COLUMN_CANDIDATES = (
    "timestamp", "time", "recorded_at", "datetime", "date_time", "t", "time_s",
    "time_us", "time_ms", "timestamp_us", "timestamp_ms", "seconds", "elapsed",
)

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def normalise_name(name: str) -> str:
    """Turn a header like 'Battery Voltage (V)' into 'battery_voltage_v'."""
    s = _SLUG_RE.sub("_", name.strip().lower()).strip("_")
    return s[:100] or "unnamed"


def guess_unit(name: str) -> str:
    """Best-effort unit guess from a column name; users can edit it later."""
    n = name.lower()
    table = (
        (("volt", "_v"), "V"), (("current", "_a"), "A"), (("temp",), "°C"),
        (("alt", "height", "_z", "_x", "_y"), "m"), (("speed", "vel", "vx", "vy", "vz"), "m/s"),
        (("lat", "lon", "heading", "yaw", "roll", "pitch", "deg"), "°"),
        (("remaining", "percent", "pct", "battery_level"), "%"), (("rpm",), "rpm"),
        (("pressure",), "hPa"), (("satellites",), "count"),
    )
    for keys, unit in table:
        if any(k in n for k in keys):
            return unit
    return ""


def parse_timestamp(raw: str, flight: Flight, unit_hint: str | None = None) -> datetime | None:
    """
    Accepts ISO-8601 strings or numeric seconds / milliseconds / microseconds.
    Numeric values are interpreted as an offset from the flight start time
    (or as a Unix epoch when they are clearly large enough to be one).
    """
    raw = raw.strip()
    if not raw:
        return None
    dt = parse_datetime(raw)
    if dt is not None:
        return dt if timezone.is_aware(dt) else timezone.make_aware(dt, dt_timezone.utc)
    try:
        num = float(raw)
    except ValueError:
        return None
    if math.isnan(num):
        return None
    # Decide the unit of a numeric timestamp.
    if unit_hint == "us":
        seconds = num / 1e6
    elif unit_hint == "ms":
        seconds = num / 1e3
    else:
        seconds = num
    # Unix epoch in seconds (after year 2001) -> absolute time.
    if unit_hint is None and 1e9 < num < 4e9:
        return datetime.fromtimestamp(num, tz=dt_timezone.utc)
    if unit_hint is None and 1e12 < num < 4e12:  # epoch milliseconds
        return datetime.fromtimestamp(num / 1e3, tz=dt_timezone.utc)
    if unit_hint is None and 1e15 < num < 4e15:  # epoch microseconds
        return datetime.fromtimestamp(num / 1e6, tz=dt_timezone.utc)
    return flight.start_time + timedelta(seconds=seconds)


def _get_or_create_sensors(flight: Flight, names: list[str], units: dict[str, str] | None, result: ImportResult):
    units = units or {}
    existing = {s.name: s for s in Sensor.objects.filter(platform=flight.platform)}
    sensors: dict[str, Sensor] = {}
    for name in names:
        if name in existing:
            sensors[name] = existing[name]
        else:
            sensors[name] = Sensor.objects.create(
                platform=flight.platform, name=name, unit=units.get(name, guess_unit(name))
            )
            result.sensors_created.append(name)
    return sensors


def _bulk_insert(records: list[TelemetryRecord]) -> None:
    TelemetryRecord.objects.bulk_create(records, batch_size=5000)


def _finalise(flight: Flight, result: ImportResult, file_format: str) -> None:
    """Update the flight end time and create data-quality alerts found during import."""
    if result.first_time and (flight.end_time is None or flight.end_time < result.last_time):
        flight.end_time = result.last_time
        flight.save(update_fields=["end_time"])
    if result.missing_values:
        Alert.objects.create(
            flight=flight, alert_type=Alert.AlertType.MISSING_DATA, severity="info",
            message=f"{result.missing_values} empty value(s) skipped during {file_format.upper()} import.",
        )
    if result.duplicate_timestamps:
        Alert.objects.create(
            flight=flight, alert_type=Alert.AlertType.DUPLICATE, severity="warning",
            message=f"{result.duplicate_timestamps} duplicate timestamp(s) found in {file_format.upper()} import.",
        )


# ---------------------------------------------------------------------------
# CSV importer
# ---------------------------------------------------------------------------
@transaction.atomic
def import_csv(flight: Flight, uploaded_file, max_rate_hz: float | None = None) -> ImportResult:
    result = ImportResult()
    raw = uploaded_file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")

    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)

    try:
        header = next(reader)
    except StopIteration:
        raise ImportError_("The file is empty.")

    header = [h.strip() for h in header]
    if len(header) < 2:
        raise ImportError_("A CSV file needs at least a timestamp column and one value column.")

    # Locate the timestamp column.
    lowered = [h.lower() for h in header]
    time_idx = next((i for i, h in enumerate(lowered) if h in TIME_COLUMN_CANDIDATES), None)
    if time_idx is None:
        time_idx = 0
        result.log(f"No recognised timestamp column, using first column '{header[0]}'.")
    unit_hint = None
    if lowered[time_idx].endswith("_us"):
        unit_hint = "us"
    elif lowered[time_idx].endswith("_ms"):
        unit_hint = "ms"

    value_cols = [(i, normalise_name(h)) for i, h in enumerate(header) if i != time_idx and h]
    sensors = _get_or_create_sensors(flight, [n for _, n in value_cols], None, result)

    limit = settings.TELEMETRY_IMPORT_MAX_RECORDS
    min_interval = timedelta(seconds=1.0 / max_rate_hz) if max_rate_hz else None
    seen_times: set[datetime] = set()
    last_kept: datetime | None = None
    batch: list[TelemetryRecord] = []

    for row_no, row in enumerate(reader, start=2):
        if not row or all(not c.strip() for c in row):
            continue
        result.total_rows += 1
        if len(row) != len(header):
            result.rejected_rows += 1
            result.log(f"Row {row_no}: expected {len(header)} columns, found {len(row)}.")
            continue
        ts = parse_timestamp(row[time_idx], flight, unit_hint)
        if ts is None:
            result.rejected_rows += 1
            result.log(f"Row {row_no}: invalid timestamp '{row[time_idx]}'.")
            continue
        if ts in seen_times:
            result.duplicate_timestamps += 1
            continue
        seen_times.add(ts)
        if min_interval and last_kept and ts - last_kept < min_interval:
            continue  # down-sampled
        last_kept = ts

        row_ok = False
        for idx, name in value_cols:
            cell = row[idx].strip()
            if cell == "" or cell.lower() in ("nan", "null", "none"):
                result.missing_values += 1
                continue
            try:
                val = float(cell)
            except ValueError:
                result.rejected_rows += 1
                result.log(f"Row {row_no}: non-numeric value '{cell}' in column '{name}'.")
                row_ok = False
                break
            if math.isnan(val) or math.isinf(val):
                result.missing_values += 1
                continue
            batch.append(TelemetryRecord(flight=flight, sensor=sensors[name], recorded_at=ts, value=val))
            row_ok = True
        if row_ok:
            result.first_time = min(result.first_time or ts, ts)
            result.last_time = max(result.last_time or ts, ts)
        if len(batch) >= 5000:
            _bulk_insert(batch)
            result.accepted_records += len(batch)
            batch = []
        if result.accepted_records + len(batch) > limit:
            result.log(f"Import stopped: record limit of {limit} reached.")
            break

    if batch:
        _bulk_insert(batch)
        result.accepted_records += len(batch)

    if result.accepted_records == 0:
        raise ImportError_("No valid telemetry records were found in the file. " + result.log_text[:300])

    result.log(f"Imported {result.accepted_records} records from {result.total_rows} rows.")
    _finalise(flight, result, "csv")
    return result


# ---------------------------------------------------------------------------
# PX4 ULog importer
# ---------------------------------------------------------------------------
# topic -> list of (field, sensor_name, unit, scale)
ULOG_FIELD_MAP: dict[str, list[tuple[str, str, str, float]]] = {
    "vehicle_gps_position": [
        ("lat", "gps_latitude", "°", 1e-7), ("lon", "gps_longitude", "°", 1e-7),
        ("alt", "gps_altitude", "m", 1e-3), ("vel_m_s", "ground_speed", "m/s", 1.0),
        ("satellites_used", "gps_satellites", "count", 1.0),
    ],
    "vehicle_local_position": [
        ("x", "local_x", "m", 1.0), ("y", "local_y", "m", 1.0), ("z", "local_z", "m", 1.0),
        ("vx", "velocity_x", "m/s", 1.0), ("vy", "velocity_y", "m/s", 1.0), ("vz", "velocity_z", "m/s", 1.0),
    ],
    "vehicle_global_position": [
        ("alt", "altitude_amsl", "m", 1.0),
    ],
    "vehicle_air_data": [
        ("baro_alt_meter", "baro_altitude", "m", 1.0),
        ("baro_temp_celcius", "baro_temperature", "°C", 1.0),   # PX4 <= 1.15
        ("ambient_temperature", "baro_temperature", "°C", 1.0),  # PX4 >= 1.16 (renamed)
        ("baro_pressure_pa", "baro_pressure", "Pa", 1.0),
    ],
    "battery_status": [
        ("voltage_v", "battery_voltage", "V", 1.0), ("current_a", "battery_current", "A", 1.0),
        ("remaining", "battery_remaining", "%", 100.0), ("temperature", "battery_temperature", "°C", 1.0),
    ],
    "airspeed": [("true_airspeed_m_s", "true_airspeed", "m/s", 1.0)],
    "vehicle_attitude": [("q", "attitude_quaternion", "", 1.0)],  # handled specially (euler angles)
    "cpuload": [("load", "cpu_load", "%", 100.0), ("ram_usage", "ram_usage", "%", 100.0)],
}


def _quaternion_to_euler_deg(q0, q1, q2, q3):
    """Convert a PX4 (w, x, y, z) quaternion to roll/pitch/yaw in degrees."""
    roll = math.atan2(2 * (q0 * q1 + q2 * q3), 1 - 2 * (q1 * q1 + q2 * q2))
    sinp = max(-1.0, min(1.0, 2 * (q0 * q2 - q3 * q1)))
    pitch = math.asin(sinp)
    yaw = math.atan2(2 * (q0 * q3 + q1 * q2), 1 - 2 * (q2 * q2 + q3 * q3))
    return math.degrees(roll), math.degrees(pitch), math.degrees(yaw)


@transaction.atomic
def import_ulog(flight: Flight, uploaded_file, max_rate_hz: float | None = 5.0) -> ImportResult:
    try:
        from pyulog import ULog
    except ImportError as exc:  # pragma: no cover
        raise ImportError_("pyulog is not installed on the server.") from exc

    result = ImportResult()
    data = uploaded_file.read()
    try:
        ulog = ULog(io.BytesIO(data), message_name_filter_list=list(ULOG_FIELD_MAP.keys()))
    except Exception as exc:  # pyulog raises generic exceptions for corrupt files
        raise ImportError_(f"Could not parse ULog file: {exc}")

    if not ulog.data_list:
        raise ImportError_("The ULog file contains none of the supported topics: " + ", ".join(ULOG_FIELD_MAP))

    # Absolute time: PX4 timestamps are microseconds since boot. If GPS UTC time is
    # present we anchor to it, otherwise to the flight's start time.
    t0_us = min(int(d.data["timestamp"][0]) for d in ulog.data_list if len(d.data["timestamp"]))
    anchor = flight.start_time
    for d in ulog.data_list:
        if d.name == "vehicle_gps_position" and "time_utc_usec" in d.data and len(d.data["time_utc_usec"]):
            utc = int(d.data["time_utc_usec"][0])
            if utc > 1e15:
                anchor = datetime.fromtimestamp(utc / 1e6, tz=dt_timezone.utc) - timedelta(
                    microseconds=int(d.data["timestamp"][0]) - t0_us
                )
                result.log(f"Anchored timestamps to GPS UTC time ({anchor:%Y-%m-%d %H:%M:%S}).")
                if flight.start_time != anchor:
                    flight.start_time = anchor
                    flight.save(update_fields=["start_time"])
                break

    # Determine sensors to create.
    sensor_specs: dict[str, str] = {}
    for d in ulog.data_list:
        for fld, sname, unit, _ in ULOG_FIELD_MAP.get(d.name, []):
            if d.name == "vehicle_attitude":
                for s in ("roll", "pitch", "yaw"):
                    sensor_specs[s] = "°"
            elif fld in d.data:
                sensor_specs[sname] = unit
    sensors = _get_or_create_sensors(flight, list(sensor_specs), sensor_specs, result)

    # 0.8 tolerance: logged messages jitter around the nominal period, and an exact
    # threshold would drop roughly half of them (e.g. 193 ms spacing vs. a 200 ms limit).
    min_gap_us = int(0.8 * 1e6 / max_rate_hz) if max_rate_hz else 0
    limit = settings.TELEMETRY_IMPORT_MAX_RECORDS
    batch: list[TelemetryRecord] = []
    seen_topics: set[str] = set()

    for d in ulog.data_list:
        if d.name in seen_topics:  # multi-instance topics: keep the first instance only
            continue
        seen_topics.add(d.name)
        ts_arr = d.data["timestamp"]
        n = len(ts_arr)
        result.total_rows += n
        last_kept = -10**12
        specs = ULOG_FIELD_MAP[d.name]
        for i in range(n):
            ts_us = int(ts_arr[i])
            if ts_us - last_kept < min_gap_us:
                continue
            last_kept = ts_us
            ts = anchor + timedelta(microseconds=ts_us - t0_us)
            result.first_time = min(result.first_time or ts, ts)
            result.last_time = max(result.last_time or ts, ts)
            if d.name == "vehicle_attitude":
                q = [float(d.data[f"q[{k}]"][i]) for k in range(4)] if "q[0]" in d.data else None
                if q is None:
                    continue
                r, p, y = _quaternion_to_euler_deg(*q)
                for sname, val in (("roll", r), ("pitch", p), ("yaw", y)):
                    batch.append(TelemetryRecord(flight=flight, sensor=sensors[sname], recorded_at=ts, value=val))
                continue
            for fld, sname, _, scale in specs:
                if fld not in d.data:
                    continue
                val = float(d.data[fld][i]) * scale
                if math.isnan(val) or math.isinf(val):
                    result.missing_values += 1
                    continue
                batch.append(TelemetryRecord(flight=flight, sensor=sensors[sname], recorded_at=ts, value=val))
            if len(batch) >= 5000:
                _bulk_insert(batch)
                result.accepted_records += len(batch)
                batch = []
            if result.accepted_records > limit:
                result.log(f"Import stopped: record limit of {limit} reached.")
                break
        result.log(f"Topic '{d.name}': {n} messages processed.")

    if batch:
        _bulk_insert(batch)
        result.accepted_records += len(batch)

    if result.accepted_records == 0:
        raise ImportError_("No telemetry records could be extracted from the ULog file.")

    result.log(f"Imported {result.accepted_records} records (down-sampled to {max_rate_hz or 'full'} Hz).")
    _finalise(flight, result, "ulg")
    return result


def import_file(flight: Flight, uploaded_file, file_format: str, max_rate_hz: float | None) -> ImportResult:
    if file_format == "csv":
        return import_csv(flight, uploaded_file, max_rate_hz)
    if file_format == "ulg":
        return import_ulog(flight, uploaded_file, max_rate_hz)
    raise ImportError_(f"Unsupported format '{file_format}'.")
