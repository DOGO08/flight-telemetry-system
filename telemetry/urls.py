from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    # Auth
    path("accounts/register/", views.register, name="register"),
    path("accounts/login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/profile/", views.profile, name="profile"),
    path("accounts/password/", auth_views.PasswordChangeView.as_view(
        template_name="registration/password_change.html", success_url="/accounts/profile/"), name="password_change"),

    # Dashboard
    path("", views.dashboard, name="dashboard"),

    # Platforms & sensors
    path("platforms/", views.platform_list, name="platform_list"),
    path("platforms/new/", views.PlatformCreateView.as_view(), name="platform_create"),
    path("platforms/<int:pk>/", views.platform_detail, name="platform_detail"),
    path("platforms/<int:pk>/edit/", views.PlatformUpdateView.as_view(), name="platform_update"),
    path("platforms/<int:pk>/delete/", views.PlatformDeleteView.as_view(), name="platform_delete"),
    path("platforms/<int:platform_pk>/sensors/new/", views.SensorCreateView.as_view(), name="sensor_create"),
    path("sensors/<int:pk>/edit/", views.SensorUpdateView.as_view(), name="sensor_update"),
    path("sensors/<int:pk>/delete/", views.SensorDeleteView.as_view(), name="sensor_delete"),

    # Flights
    path("flights/", views.flight_list, name="flight_list"),
    path("flights/new/", views.FlightCreateView.as_view(), name="flight_create"),
    path("flights/<int:pk>/", views.flight_detail, name="flight_detail"),
    path("flights/<int:pk>/edit/", views.FlightUpdateView.as_view(), name="flight_update"),
    path("flights/<int:pk>/delete/", views.FlightDeleteView.as_view(), name="flight_delete"),
    path("flights/<int:pk>/import/", views.flight_import, name="flight_import"),
    path("flights/<int:pk>/analyze/", views.flight_analyze, name="flight_analyze"),
    path("flights/<int:pk>/report/", views.report_generate, name="report_generate"),
    path("flights/<int:pk>/export.csv", views.flight_export_csv, name="flight_export_csv"),
    path("imports/<int:pk>/", views.import_detail, name="import_detail"),
    path("compare/", views.compare, name="compare"),

    # Alerts & rules
    path("alerts/", views.alert_list, name="alert_list"),
    path("alerts/<int:pk>/ack/", views.alert_acknowledge, name="alert_acknowledge"),
    path("rules/", views.rule_list, name="rule_list"),
    path("rules/new/", views.RuleCreateView.as_view(), name="rule_create"),
    path("rules/<int:pk>/edit/", views.RuleUpdateView.as_view(), name="rule_update"),
    path("rules/<int:pk>/delete/", views.RuleDeleteView.as_view(), name="rule_delete"),

    # Reports
    path("reports/", views.report_list, name="report_list"),
    path("reports/<int:pk>/", views.report_detail, name="report_detail"),
    path("reports/<int:pk>/download/", views.report_download, name="report_download"),
    path("reports/<int:pk>/json/", views.report_json, name="report_json"),
    path("reports/<int:pk>/delete/", views.ReportDeleteView.as_view(), name="report_delete"),

    # JSON API for charts
    path("api/flights/<int:pk>/series/", views.api_flight_series, name="api_flight_series"),
    path("api/flights/<int:pk>/stats/", views.api_flight_stats, name="api_flight_stats"),
    path("api/compare/", views.api_compare_series, name="api_compare_series"),
]
