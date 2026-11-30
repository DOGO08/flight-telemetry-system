"""
Relational data model for the Flight Telemetry and Data Analysis System.

Tables (9):
    User              - accounts and access roles (extends Django's AbstractUser)
    Platform          - aircraft / UAV registered by a user
    Sensor            - measurement channel definition belonging to a platform
    Flight            - one recorded flight session of a platform
    TelemetryRecord   - timestamped value of a sensor inside a flight
    TelemetryImport   - audit log of every file import (format, counts, messages)
    ThresholdRule     - user-configurable min/max warning rules
    Alert             - data-quality notices and threshold exceedances
    AnalysisReport    - generated flight summaries (JSON + downloadable PDF)
"""

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse


class User(AbstractUser):
    """Custom user with a role used for access control."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Administrator"
        ANALYST = "analyst", "Analyst"
        VIEWER = "viewer", "Viewer"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.ANALYST)
    organization = models.CharField(max_length=120, blank=True)

    class Meta:
        db_table = "users"

    @property
    def full_name(self) -> str:
        return self.get_full_name() or self.username

    @property
    def can_edit(self) -> bool:
        """Viewers have read-only access; analysts and admins can modify data."""
        return self.role in (self.Role.ADMIN, self.Role.ANALYST) or self.is_superuser

    def __str__(self):
        return f"{self.full_name} ({self.get_role_display()})"


class Platform(models.Model):
    """An aircraft, helicopter, multirotor, etc. owned by a user."""

    class PlatformType(models.TextChoices):
        FIXED_WING = "fixed_wing", "Fixed-wing aircraft"
        HELICOPTER = "helicopter", "Helicopter"
        MULTIROTOR = "multirotor", "Multirotor UAV"
        VTOL = "vtol", "VTOL UAV"
        ROVER = "rover", "Ground rover"
        OTHER = "other", "Other"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="platforms")
    name = models.CharField(max_length=100)
    platform_type = models.CharField(max_length=20, choices=PlatformType.choices, default=PlatformType.MULTIROTOR)
    manufacturer = models.CharField(max_length=100, blank=True)
    model_name = models.CharField("Model", max_length=100, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "platforms"
        ordering = ["name"]
        unique_together = [("owner", "name")]

    def get_absolute_url(self):
        return reverse("platform_detail", args=[self.pk])

    def __str__(self):
        return self.name


class Sensor(models.Model):
    """A measurement channel (e.g. 'altitude', 'battery_voltage') of a platform."""

    platform = models.ForeignKey(Platform, on_delete=models.CASCADE, related_name="sensors")
    name = models.CharField(max_length=100, help_text="Column / field name used in imported files.")
    display_name = models.CharField(max_length=100, blank=True)
    unit = models.CharField(max_length=30, blank=True)
    description = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sensors"
        ordering = ["name"]
        unique_together = [("platform", "name")]

    @property
    def label(self) -> str:
        base = self.display_name or self.name
        return f"{base} ({self.unit})" if self.unit else base

    def __str__(self):
        return f"{self.platform.name}: {self.name}"


class Flight(models.Model):
    """A single flight session of a platform."""

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        COMPLETED = "completed", "Completed"
        ABORTED = "aborted", "Aborted"

    platform = models.ForeignKey(Platform, on_delete=models.CASCADE, related_name="flights")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="flights")
    title = models.CharField(max_length=150)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    location = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETED)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "flights"
        ordering = ["-start_time"]

    @property
    def duration(self):
        if self.start_time and self.end_time:
            return self.end_time - self.start_time
        return None

    @property
    def duration_display(self) -> str:
        d = self.duration
        if d is None:
            return "—"
        total = int(d.total_seconds())
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def get_absolute_url(self):
        return reverse("flight_detail", args=[self.pk])

    def __str__(self):
        return f"{self.title} ({self.platform.name})"


class TelemetryRecord(models.Model):
    """One timestamped measurement collected during a flight."""

    flight = models.ForeignKey(Flight, on_delete=models.CASCADE, related_name="records")
    sensor = models.ForeignKey(Sensor, on_delete=models.CASCADE, related_name="records")
    recorded_at = models.DateTimeField()
    value = models.FloatField()

    class Meta:
        db_table = "telemetry_records"
        ordering = ["recorded_at"]
        indexes = [
            models.Index(fields=["flight", "sensor", "recorded_at"], name="idx_rec_flight_sensor_time"),
        ]

    def __str__(self):
        return f"{self.sensor.name}={self.value} @ {self.recorded_at:%H:%M:%S}"


class TelemetryImport(models.Model):
    """Audit log of a telemetry file import."""

    class Format(models.TextChoices):
        CSV = "csv", "CSV (wide format)"
        ULOG = "ulg", "PX4 ULog (.ulg)"

    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        PARTIAL = "partial", "Completed with warnings"
        FAILED = "failed", "Failed"

    flight = models.ForeignKey(Flight, on_delete=models.CASCADE, related_name="imports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    file_name = models.CharField(max_length=255)
    file_format = models.CharField(max_length=10, choices=Format.choices)
    status = models.CharField(max_length=10, choices=Status.choices)
    total_rows = models.PositiveIntegerField(default=0)
    accepted_records = models.PositiveIntegerField(default=0)
    rejected_rows = models.PositiveIntegerField(default=0)
    log = models.TextField(blank=True, help_text="Validation messages produced during import.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "telemetry_imports"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.file_name} -> {self.flight}"


class ThresholdRule(models.Model):
    """A configurable warning rule: value outside [min_value, max_value] raises an alert."""

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        CRITICAL = "critical", "Critical"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="threshold_rules")
    platform = models.ForeignKey(
        Platform, on_delete=models.CASCADE, null=True, blank=True, related_name="threshold_rules",
        help_text="Leave empty to apply the rule to all of your platforms.",
    )
    sensor_name = models.CharField(max_length=100, help_text="Sensor name the rule applies to (e.g. battery_voltage).")
    min_value = models.FloatField(null=True, blank=True)
    max_value = models.FloatField(null=True, blank=True)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.WARNING)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "threshold_rules"
        ordering = ["sensor_name"]

    def __str__(self):
        scope = self.platform.name if self.platform else "all platforms"
        return f"{self.sensor_name} [{self.min_value}, {self.max_value}] ({scope})"


class Alert(models.Model):
    """A data-quality notice or threshold exceedance detected for a flight."""

    class AlertType(models.TextChoices):
        THRESHOLD = "threshold", "Threshold exceeded"
        MISSING_DATA = "missing_data", "Missing data"
        GAP = "gap", "Time gap"
        OUTLIER = "outlier", "Statistical outlier"
        DUPLICATE = "duplicate", "Duplicate timestamp"
        FLAT = "flat", "Constant signal"

    flight = models.ForeignKey(Flight, on_delete=models.CASCADE, related_name="alerts")
    sensor = models.ForeignKey(Sensor, on_delete=models.CASCADE, null=True, blank=True, related_name="alerts")
    # CASCADE (not SET_NULL) keeps bulk deletes of large flights on Django's single-query fast path.
    record = models.ForeignKey(TelemetryRecord, on_delete=models.CASCADE, null=True, blank=True, related_name="alerts")
    rule = models.ForeignKey(ThresholdRule, on_delete=models.SET_NULL, null=True, blank=True, related_name="alerts")
    alert_type = models.CharField(max_length=20, choices=AlertType.choices)
    severity = models.CharField(max_length=10, choices=ThresholdRule.Severity.choices, default=ThresholdRule.Severity.WARNING)
    message = models.CharField(max_length=255)
    occurred_at = models.DateTimeField(null=True, blank=True)
    is_acknowledged = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "alerts"
        ordering = ["-severity", "occurred_at"]

    def __str__(self):
        return f"[{self.get_severity_display()}] {self.message}"


class AnalysisReport(models.Model):
    """A generated flight summary stored as JSON, with an optional PDF file."""

    flight = models.ForeignKey(Flight, on_delete=models.CASCADE, related_name="reports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="reports")
    title = models.CharField(max_length=150)
    summary = models.JSONField(default=dict, help_text="Statistics, alert counts and metadata.")
    pdf_file = models.FileField(upload_to="reports/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "analysis_reports"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.created_at:%Y-%m-%d %H:%M})"
