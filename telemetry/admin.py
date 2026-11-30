from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Alert, AnalysisReport, Flight, Platform, Sensor, TelemetryImport, TelemetryRecord, ThresholdRule, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "email", "first_name", "last_name", "role", "is_staff")
    list_filter = ("role", "is_staff", "is_active")
    fieldsets = BaseUserAdmin.fieldsets + (("Telemetry system", {"fields": ("role", "organization")}),)
    add_fieldsets = BaseUserAdmin.add_fieldsets + (("Telemetry system", {"fields": ("role", "organization")}),)


class SensorInline(admin.TabularInline):
    model = Sensor
    extra = 0


@admin.register(Platform)
class PlatformAdmin(admin.ModelAdmin):
    list_display = ("name", "platform_type", "owner", "created_at")
    list_filter = ("platform_type",)
    search_fields = ("name", "owner__username")
    inlines = [SensorInline]


@admin.register(Sensor)
class SensorAdmin(admin.ModelAdmin):
    list_display = ("name", "platform", "unit")
    search_fields = ("name", "platform__name")


@admin.register(Flight)
class FlightAdmin(admin.ModelAdmin):
    list_display = ("title", "platform", "start_time", "end_time", "status")
    list_filter = ("status", "platform__platform_type")
    search_fields = ("title", "platform__name")
    date_hierarchy = "start_time"


@admin.register(TelemetryRecord)
class TelemetryRecordAdmin(admin.ModelAdmin):
    list_display = ("flight", "sensor", "recorded_at", "value")
    list_select_related = ("flight", "sensor")
    raw_id_fields = ("flight", "sensor")


@admin.register(TelemetryImport)
class TelemetryImportAdmin(admin.ModelAdmin):
    list_display = ("file_name", "flight", "file_format", "status", "accepted_records", "rejected_rows", "created_at")
    list_filter = ("file_format", "status")


@admin.register(ThresholdRule)
class ThresholdRuleAdmin(admin.ModelAdmin):
    list_display = ("sensor_name", "platform", "min_value", "max_value", "severity", "is_active", "owner")
    list_filter = ("severity", "is_active")


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = ("flight", "alert_type", "severity", "message", "occurred_at", "is_acknowledged")
    list_filter = ("alert_type", "severity", "is_acknowledged")


@admin.register(AnalysisReport)
class AnalysisReportAdmin(admin.ModelAdmin):
    list_display = ("title", "flight", "user", "created_at")
