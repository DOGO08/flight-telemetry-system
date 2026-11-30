import csv
import json

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, UpdateView

from .forms import (FlightFilterForm, FlightForm, PlatformForm, ProfileForm, RegisterForm, SensorForm,
                    TelemetryUploadForm, ThresholdRuleForm)
from .models import Alert, AnalysisReport, Flight, Platform, Sensor, TelemetryImport, TelemetryRecord, ThresholdRule
from .services import analysis, importers, reports


# ---------------------------------------------------------------------------
# Access helpers
# ---------------------------------------------------------------------------
class EditorRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Only analysts/admins may create, edit or delete."""

    def test_func(self):
        return self.request.user.can_edit

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            messages.error(self.request, "Your role (Viewer) does not allow modifying data.")
            return redirect("dashboard")
        return super().handle_no_permission()


def editor_required(view):
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.can_edit:
            messages.error(request, "Your role (Viewer) does not allow modifying data.")
            return redirect("dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def user_flights(user):
    return Flight.objects.filter(platform__owner=user).select_related("platform").order_by("-start_time")


PREFERRED_CHART_SENSORS = (
    "altitude", "baro_altitude", "gps_altitude", "battery_voltage", "battery_remaining",
    "ground_speed", "roll", "pitch",
)


def default_chart_sensors(stats, limit=3):
    """Pick a readable default selection: well-known flight channels first, then whatever exists."""
    by_name = {s["name"]: s["sensor_id"] for s in stats}
    chosen = [by_name[n] for n in PREFERRED_CHART_SENSORS if n in by_name][:limit]
    for s in stats:
        if len(chosen) >= limit:
            break
        if s["sensor_id"] not in chosen:
            chosen.append(s["sensor_id"])
    return chosen


def get_user_flight(request, pk):
    return get_object_or_404(user_flights(request.user), pk=pk)


# ---------------------------------------------------------------------------
# Auth & profile
# ---------------------------------------------------------------------------
def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, f"Welcome, {user.full_name}! Your account has been created.")
        return redirect("dashboard")
    return render(request, "registration/register.html", {"form": form})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile updated.")
        return redirect("profile")
    return render(request, "telemetry/profile.html", {"form": form})


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@login_required
def dashboard(request):
    user = request.user
    flights = user_flights(user).annotate(
        record_count=Count("records", distinct=True), alert_count=Count("alerts", distinct=True)
    )
    ctx = {
        "stats": analysis.flights_summary_for_user(user),
        "recent_flights": flights[:6],
        "recent_alerts": Alert.objects.filter(flight__platform__owner=user, is_acknowledged=False)
        .select_related("flight", "sensor")[:8],
        "platform_counts": list(
            Platform.objects.filter(owner=user).values("platform_type").annotate(n=Count("id")).order_by("-n")
        ),
        "durations": analysis.recent_flight_durations(user),
        "platform_type_labels": dict(Platform.PlatformType.choices),
    }
    return render(request, "telemetry/dashboard.html", ctx)


# ---------------------------------------------------------------------------
# Platforms
# ---------------------------------------------------------------------------
@login_required
def platform_list(request):
    platforms = Platform.objects.filter(owner=request.user).annotate(
        flight_count=Count("flights", distinct=True), sensor_count=Count("sensors", distinct=True)
    )
    return render(request, "telemetry/platform_list.html", {"platforms": platforms})


@login_required
def platform_detail(request, pk):
    platform = get_object_or_404(Platform, pk=pk, owner=request.user)
    flights = platform.flights.annotate(record_count=Count("records")).order_by("-start_time")
    sensors = platform.sensors.annotate(record_count=Count("records")).order_by("name")
    return render(request, "telemetry/platform_detail.html", {"platform": platform, "flights": flights, "sensors": sensors})


class PlatformCreateView(EditorRequiredMixin, CreateView):
    model = Platform
    form_class = PlatformForm
    template_name = "telemetry/platform_form.html"

    def form_valid(self, form):
        form.instance.owner = self.request.user
        messages.success(self.request, "Platform created.")
        return super().form_valid(form)


class PlatformUpdateView(EditorRequiredMixin, UpdateView):
    model = Platform
    form_class = PlatformForm
    template_name = "telemetry/platform_form.html"

    def get_queryset(self):
        return Platform.objects.filter(owner=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, "Platform updated.")
        return super().form_valid(form)


class PlatformDeleteView(EditorRequiredMixin, DeleteView):
    model = Platform
    template_name = "telemetry/confirm_delete.html"
    success_url = reverse_lazy("platform_list")

    def get_queryset(self):
        return Platform.objects.filter(owner=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, "Platform and all related flights deleted.")
        return super().form_valid(form)


# ---------------------------------------------------------------------------
# Sensors
# ---------------------------------------------------------------------------
class SensorCreateView(EditorRequiredMixin, CreateView):
    model = Sensor
    form_class = SensorForm
    template_name = "telemetry/sensor_form.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.platform = get_object_or_404(Platform, pk=kwargs["platform_pk"], owner=request.user)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.platform = self.platform
        messages.success(self.request, "Sensor added.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        return super().get_context_data(platform=self.platform, **kwargs)

    def get_success_url(self):
        return self.platform.get_absolute_url()


class SensorUpdateView(EditorRequiredMixin, UpdateView):
    model = Sensor
    form_class = SensorForm
    template_name = "telemetry/sensor_form.html"

    def get_queryset(self):
        return Sensor.objects.filter(platform__owner=self.request.user)

    def get_context_data(self, **kwargs):
        return super().get_context_data(platform=self.object.platform, **kwargs)

    def get_success_url(self):
        messages.success(self.request, "Sensor updated.")
        return self.object.platform.get_absolute_url()


class SensorDeleteView(EditorRequiredMixin, DeleteView):
    model = Sensor
    template_name = "telemetry/confirm_delete.html"

    def get_queryset(self):
        return Sensor.objects.filter(platform__owner=self.request.user)

    def get_success_url(self):
        messages.success(self.request, "Sensor deleted.")
        return self.object.platform.get_absolute_url()


# ---------------------------------------------------------------------------
# Flights
# ---------------------------------------------------------------------------
@login_required
def flight_list(request):
    form = FlightFilterForm(request.GET or None, user=request.user)
    flights = user_flights(request.user).annotate(
        record_count=Count("records", distinct=True), alert_count=Count("alerts", distinct=True)
    )
    if form.is_valid():
        cd = form.cleaned_data
        if cd.get("platform"):
            flights = flights.filter(platform=cd["platform"])
        if cd.get("status"):
            flights = flights.filter(status=cd["status"])
        if cd.get("date_from"):
            flights = flights.filter(start_time__date__gte=cd["date_from"])
        if cd.get("date_to"):
            flights = flights.filter(start_time__date__lte=cd["date_to"])
        if cd.get("q"):
            flights = flights.filter(Q(title__icontains=cd["q"]) | Q(notes__icontains=cd["q"]) | Q(location__icontains=cd["q"]))
    paginator = Paginator(flights, 15)
    page = paginator.get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "telemetry/flight_list.html", {"form": form, "page": page, "querystring": query.urlencode()})


@login_required
def flight_detail(request, pk):
    flight = get_user_flight(request, pk)
    stats = analysis.sensor_statistics(flight)
    overview = analysis.flight_overview(flight)
    sensors = Sensor.objects.filter(records__flight=flight).distinct()
    ctx = {
        "flight": flight,
        "stats": stats,
        "overview": overview,
        "sensors": sensors,
        "alerts": flight.alerts.select_related("sensor", "rule"),
        "imports": flight.imports.all()[:5],
        "reports": flight.reports.all()[:5],
        "upload_form": TelemetryUploadForm(),
        "default_sensor_ids": default_chart_sensors(stats),
    }
    return render(request, "telemetry/flight_detail.html", ctx)


class FlightCreateView(EditorRequiredMixin, CreateView):
    model = Flight
    form_class = FlightForm
    template_name = "telemetry/flight_form.html"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def get_initial(self):
        initial = super().get_initial()
        if "platform" in self.request.GET:
            initial["platform"] = self.request.GET["platform"]
        initial.setdefault("start_time", timezone.localtime().strftime("%Y-%m-%dT%H:%M"))
        return initial

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, "Flight created. You can now import telemetry.")
        return super().form_valid(form)


class FlightUpdateView(EditorRequiredMixin, UpdateView):
    model = Flight
    form_class = FlightForm
    template_name = "telemetry/flight_form.html"

    def get_queryset(self):
        return user_flights(self.request.user)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        messages.success(self.request, "Flight updated.")
        return super().form_valid(form)


class FlightDeleteView(EditorRequiredMixin, DeleteView):
    model = Flight
    template_name = "telemetry/confirm_delete.html"
    success_url = reverse_lazy("flight_list")

    def get_queryset(self):
        return user_flights(self.request.user)

    def form_valid(self, form):
        messages.success(self.request, "Flight deleted.")
        return super().form_valid(form)


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
@editor_required
@require_POST
def flight_import(request, pk):
    flight = get_user_flight(request, pk)
    form = TelemetryUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        for field, errs in form.errors.items():
            messages.error(request, f"{field}: {' '.join(errs)}")
        return redirect(flight)
    f = form.cleaned_data["file"]
    fmt = form.cleaned_data["file_format"]
    rate = form.cleaned_data.get("max_rate_hz")
    try:
        result = importers.import_file(flight, f, fmt, rate)
    except importers.ImportError_ as exc:
        TelemetryImport.objects.create(
            flight=flight, user=request.user, file_name=f.name, file_format=fmt,
            status=TelemetryImport.Status.FAILED, log=str(exc),
        )
        messages.error(request, f"Import failed: {exc}")
        return redirect(flight)
    TelemetryImport.objects.create(
        flight=flight, user=request.user, file_name=f.name, file_format=fmt, status=result.status,
        total_rows=result.total_rows, accepted_records=result.accepted_records,
        rejected_rows=result.rejected_rows, log=result.log_text,
    )
    n_alerts = analysis.run_alert_detection(flight, request.user)
    msg = f"Imported {result.accepted_records:,} records"
    if result.sensors_created:
        msg += f", created {len(result.sensors_created)} new sensor(s)"
    if result.rejected_rows:
        msg += f", rejected {result.rejected_rows} row(s)"
    msg += f". Alert detection produced {n_alerts} notice(s)."
    (messages.warning if result.status == "partial" else messages.success)(request, msg)
    return redirect(flight)


@login_required
def import_detail(request, pk):
    imp = get_object_or_404(TelemetryImport.objects.select_related("flight"), pk=pk, flight__platform__owner=request.user)
    return render(request, "telemetry/import_detail.html", {"imp": imp})


# ---------------------------------------------------------------------------
# Analysis / alerts
# ---------------------------------------------------------------------------
@editor_required
@require_POST
def flight_analyze(request, pk):
    flight = get_user_flight(request, pk)
    n = analysis.run_alert_detection(flight, request.user)
    messages.info(request, f"Analysis complete: {n} alert(s) detected.")
    return redirect(flight)


@login_required
def alert_list(request):
    alerts = Alert.objects.filter(flight__platform__owner=request.user).select_related("flight", "sensor", "flight__platform")
    severity = request.GET.get("severity")
    if severity:
        alerts = alerts.filter(severity=severity)
    if request.GET.get("open") == "1":
        alerts = alerts.filter(is_acknowledged=False)
    page = Paginator(alerts.order_by("-created_at"), 25).get_page(request.GET.get("page"))
    return render(request, "telemetry/alert_list.html", {"page": page, "severity": severity})


@editor_required
@require_POST
def alert_acknowledge(request, pk):
    alert = get_object_or_404(Alert, pk=pk, flight__platform__owner=request.user)
    alert.is_acknowledged = not alert.is_acknowledged
    alert.save(update_fields=["is_acknowledged"])
    return redirect(request.POST.get("next") or alert.flight)


# ---------------------------------------------------------------------------
# Threshold rules
# ---------------------------------------------------------------------------
@login_required
def rule_list(request):
    rules = ThresholdRule.objects.filter(owner=request.user).select_related("platform")
    return render(request, "telemetry/rule_list.html", {"rules": rules})


class RuleCreateView(EditorRequiredMixin, CreateView):
    model = ThresholdRule
    form_class = ThresholdRuleForm
    template_name = "telemetry/rule_form.html"
    success_url = reverse_lazy("rule_list")

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        form.instance.owner = self.request.user
        messages.success(self.request, "Threshold rule created. Re-run analysis on flights to apply it.")
        return super().form_valid(form)


class RuleUpdateView(EditorRequiredMixin, UpdateView):
    model = ThresholdRule
    form_class = ThresholdRuleForm
    template_name = "telemetry/rule_form.html"
    success_url = reverse_lazy("rule_list")

    def get_queryset(self):
        return ThresholdRule.objects.filter(owner=self.request.user)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}


class RuleDeleteView(EditorRequiredMixin, DeleteView):
    model = ThresholdRule
    template_name = "telemetry/confirm_delete.html"
    success_url = reverse_lazy("rule_list")

    def get_queryset(self):
        return ThresholdRule.objects.filter(owner=self.request.user)


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------
@login_required
def compare(request):
    flights = user_flights(request.user).annotate(record_count=Count("records")).filter(record_count__gt=0)
    selected_ids = [int(x) for x in request.GET.getlist("flights") if x.isdigit()]
    selected = list(flights.filter(pk__in=selected_ids)) if selected_ids else []
    sensor_names = []
    if selected:
        # Sensors present in *all* selected flights.
        sets = [
            set(Sensor.objects.filter(records__flight=f).values_list("name", flat=True).distinct()) for f in selected
        ]
        sensor_names = sorted(set.intersection(*sets)) if sets else []
    sensor_name = request.GET.get("sensor") or (sensor_names[0] if sensor_names else "")
    stats = []
    if selected and sensor_name:
        for f in selected:
            s = next((x for x in analysis.sensor_statistics(f) if x["name"] == sensor_name), None)
            stats.append({"flight": f, "stat": s})
    return render(request, "telemetry/compare.html", {
        "flights": flights, "selected": selected, "selected_ids": selected_ids,
        "sensor_names": sensor_names, "sensor_name": sensor_name, "stats": stats,
    })


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
@editor_required
@require_POST
def report_generate(request, pk):
    flight = get_user_flight(request, pk)
    report = reports.generate_report(flight, request.user)
    messages.success(request, "Report generated.")
    return redirect("report_detail", report.pk)


@login_required
def report_list(request):
    qs = AnalysisReport.objects.filter(flight__platform__owner=request.user).select_related("flight", "flight__platform", "user")
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "telemetry/report_list.html", {"page": page})


@login_required
def report_detail(request, pk):
    report = get_object_or_404(AnalysisReport.objects.select_related("flight"), pk=pk, flight__platform__owner=request.user)
    return render(request, "telemetry/report_detail.html", {"report": report, "summary": report.summary})


@login_required
def report_download(request, pk):
    report = get_object_or_404(AnalysisReport, pk=pk, flight__platform__owner=request.user)
    stored = report.pdf_file and report.pdf_file.storage.exists(report.pdf_file.name)
    if not stored:
        # The stored file is missing (e.g. ephemeral disk wiped by a redeploy): regenerate from the JSON summary.
        pdf = reports.render_pdf(report.summary)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="flight_report_{report.flight_id}.pdf"'
        return resp
    return FileResponse(report.pdf_file.open("rb"), as_attachment=True, filename=report.pdf_file.name.split("/")[-1])


@login_required
def report_json(request, pk):
    report = get_object_or_404(AnalysisReport, pk=pk, flight__platform__owner=request.user)
    resp = JsonResponse(report.summary, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = f'attachment; filename="flight_report_{report.flight_id}.json"'
    return resp


class ReportDeleteView(EditorRequiredMixin, DeleteView):
    model = AnalysisReport
    template_name = "telemetry/confirm_delete.html"
    success_url = reverse_lazy("report_list")

    def get_queryset(self):
        return AnalysisReport.objects.filter(flight__platform__owner=self.request.user)


# ---------------------------------------------------------------------------
# Exports & JSON APIs used by the charts
# ---------------------------------------------------------------------------
@login_required
def flight_export_csv(request, pk):
    """Export the flight's telemetry in wide CSV format (re-importable)."""
    flight = get_user_flight(request, pk)
    sensors = list(Sensor.objects.filter(records__flight=flight).distinct().order_by("name"))
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="flight_{flight.pk}_telemetry.csv"'
    writer = csv.writer(resp)
    writer.writerow(["timestamp"] + [s.name for s in sensors])
    idx = {s.id: i for i, s in enumerate(sensors)}
    current_ts, row = None, None
    for ts, sid, val in TelemetryRecord.objects.filter(flight=flight).order_by("recorded_at").values_list("recorded_at", "sensor_id", "value"):
        if ts != current_ts:
            if row is not None:
                writer.writerow(row)
            current_ts, row = ts, [ts.isoformat()] + [""] * len(sensors)
        row[idx[sid] + 1] = val
    if row is not None:
        writer.writerow(row)
    return resp


@login_required
def api_flight_series(request, pk):
    flight = get_user_flight(request, pk)
    ids = [int(x) for x in request.GET.get("sensors", "").split(",") if x.isdigit()]
    relative = request.GET.get("relative") == "1"
    start = parse_datetime(request.GET.get("start", "") or "") or None
    end = parse_datetime(request.GET.get("end", "") or "") or None
    sensors = Sensor.objects.filter(pk__in=ids, platform=flight.platform)
    series = [analysis.sensor_series(flight, s, relative=relative, start=start, end=end) for s in sensors]
    return JsonResponse({"flight": flight.title, "series": series})


@login_required
def api_compare_series(request):
    ids = [int(x) for x in request.GET.getlist("flights") if x.isdigit()]
    name = request.GET.get("sensor", "")
    out = []
    for flight in user_flights(request.user).filter(pk__in=ids):
        sensor = Sensor.objects.filter(platform=flight.platform, name=name).first()
        if sensor is None:
            continue
        s = analysis.sensor_series(flight, sensor, relative=True)
        s["label"] = f"{flight.title} ({flight.platform.name})"
        out.append(s)
    return JsonResponse({"sensor": name, "series": out})


@login_required
def api_flight_stats(request, pk):
    flight = get_user_flight(request, pk)
    stats = analysis.sensor_statistics(flight)
    for s in stats:
        s["first_time"] = s["first_time"].isoformat()
        s["last_time"] = s["last_time"].isoformat()
    return JsonResponse({"flight": flight.title, "statistics": stats})
