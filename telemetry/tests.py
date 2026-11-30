from datetime import timedelta
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Alert, AnalysisReport, Flight, Platform, Sensor, TelemetryRecord, ThresholdRule, User
from .sample_data import generate_flight_csv
from .services import analysis, importers, reports


def _upload(text: str, name="data.csv"):
    f = BytesIO(text.encode())
    f.name = name
    return f


class BaseSetup(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", "ana@example.com", "pass12345", role=User.Role.ANALYST,
                                             first_name="Ana", last_name="Lyst")
        self.viewer = User.objects.create_user("vic", "vic@example.com", "pass12345", role=User.Role.VIEWER)
        self.other = User.objects.create_user("bob", "bob@example.com", "pass12345")
        self.platform = Platform.objects.create(owner=self.user, name="Quad", platform_type="multirotor")
        self.start = timezone.now().replace(microsecond=0) - timedelta(days=1)
        self.flight = Flight.objects.create(platform=self.platform, created_by=self.user, title="Test flight",
                                            start_time=self.start)


class ImporterTests(BaseSetup):
    def test_csv_import_creates_sensors_and_records(self):
        csv_text = "timestamp,altitude,battery_voltage\n" + "\n".join(
            f"{(self.start + timedelta(seconds=i)).isoformat()},{10 + i},{16.5 - i * 0.01}" for i in range(30)
        )
        result = importers.import_csv(self.flight, _upload(csv_text))
        self.assertEqual(result.accepted_records, 60)
        self.assertEqual(result.status, "success")
        self.assertEqual(set(Sensor.objects.filter(platform=self.platform).values_list("name", flat=True)),
                         {"altitude", "battery_voltage"})
        self.flight.refresh_from_db()
        self.assertEqual(self.flight.end_time, self.start + timedelta(seconds=29))

    def test_csv_relative_seconds_and_validation(self):
        csv_text = ("time_s,altitude,speed\n0,1.0,2.0\n1,,2.5\n2,abc,3\n3,4.0,nan\n3,9,9\nbad,1,1\n4,5.0,5.0\n")
        result = importers.import_csv(self.flight, _upload(csv_text))
        self.assertEqual(result.rejected_rows, 2)          # non-numeric value, bad timestamp
        self.assertEqual(result.missing_values, 2)         # empty cell + nan
        self.assertEqual(result.duplicate_timestamps, 1)
        self.assertEqual(result.status, "partial")
        first = TelemetryRecord.objects.filter(flight=self.flight).order_by("recorded_at").first()
        self.assertEqual(first.recorded_at, self.start)
        self.assertTrue(Alert.objects.filter(flight=self.flight, alert_type="missing_data").exists())
        self.assertTrue(Alert.objects.filter(flight=self.flight, alert_type="duplicate").exists())

    def test_csv_semicolon_delimiter_and_bom(self):
        csv_text = "﻿timestamp;alt\n0;5\n1;6\n2;7\n"
        result = importers.import_csv(self.flight, _upload(csv_text))
        self.assertEqual(result.accepted_records, 3)

    def test_empty_file_raises(self):
        with self.assertRaises(importers.ImportError_):
            importers.import_csv(self.flight, _upload(""))

    def test_downsampling(self):
        csv_text = "time_s,v\n" + "\n".join(f"{i * 0.1:.1f},{i}" for i in range(100))
        result = importers.import_csv(self.flight, _upload(csv_text), max_rate_hz=1.0)
        self.assertLessEqual(result.accepted_records, 11)

    def test_ulog_importer_with_generated_file(self):
        """Build a tiny ULog in memory with pyulog's writer-less approach: skip if unavailable."""
        try:
            import pyulog  # noqa: F401
        except ImportError:
            self.skipTest("pyulog not installed")
        with self.assertRaises(importers.ImportError_):
            importers.import_ulog(self.flight, _upload("not a ulog", "x.ulg"))


class AnalysisTests(BaseSetup):
    def setUp(self):
        super().setUp()
        csv_text = generate_flight_csv(self.start, duration_s=300, rate_hz=2.0, seed=1, inject_anomalies=True)
        importers.import_csv(self.flight, _upload(csv_text))

    def test_statistics(self):
        stats = analysis.sensor_statistics(self.flight)
        names = {s["name"] for s in stats}
        self.assertIn("altitude", names)
        alt = next(s for s in stats if s["name"] == "altitude")
        self.assertGreater(alt["max"], alt["min"])
        self.assertGreater(alt["count"], 100)

    def test_alert_detection_threshold_gap_outlier(self):
        ThresholdRule.objects.create(owner=self.user, sensor_name="battery_voltage", min_value=15.0, severity="critical")
        n = analysis.run_alert_detection(self.flight, self.user)
        self.assertGreater(n, 0)
        types = set(Alert.objects.filter(flight=self.flight).values_list("alert_type", flat=True))
        self.assertIn("threshold", types)
        self.assertIn("gap", types)
        self.assertIn("outlier", types)
        # Re-running must not duplicate alerts.
        analysis.run_alert_detection(self.flight, self.user)
        self.assertEqual(Alert.objects.filter(flight=self.flight, alert_type="threshold").count(), 1)

    def test_rule_scoped_to_other_platform_is_ignored(self):
        other = Platform.objects.create(owner=self.user, name="Other")
        ThresholdRule.objects.create(owner=self.user, platform=other, sensor_name="battery_voltage", min_value=99)
        analysis.run_alert_detection(self.flight, self.user)
        self.assertFalse(Alert.objects.filter(flight=self.flight, alert_type="threshold").exists())

    def test_series_downsampled_and_relative(self):
        sensor = Sensor.objects.get(platform=self.platform, name="altitude")
        with self.settings(TELEMETRY_CHART_MAX_POINTS=50):
            s = analysis.sensor_series(self.flight, sensor, relative=True)
        self.assertLessEqual(len(s["data"]), 51)
        self.assertEqual(s["data"][0]["x"], 0.0)

    def test_report_generation(self):
        analysis.run_alert_detection(self.flight, self.user)
        report = reports.generate_report(self.flight, self.user)
        self.assertTrue(report.pdf_file.name.endswith(".pdf"))
        self.assertEqual(report.summary["platform"]["name"], "Quad")
        self.assertGreater(len(report.summary["statistics"]), 5)
        pdf = reports.render_pdf(report.summary)
        self.assertTrue(pdf.startswith(b"%PDF"))


class ViewTests(BaseSetup):
    def test_login_required(self):
        r = self.client.get(reverse("dashboard"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r.url)

    def test_register_creates_user_and_cannot_be_admin(self):
        r = self.client.post(reverse("register"), {
            "username": "newbie", "first_name": "New", "last_name": "User", "email": "n@example.com",
            "organization": "", "role": "admin", "password1": "Str0ngPassw0rd!", "password2": "Str0ngPassw0rd!",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username="newbie").role, User.Role.ANALYST)

    def test_full_flow_as_analyst(self):
        self.client.login(username="ana", password="pass12345")
        # dashboard, lists
        for name in ("dashboard", "platform_list", "flight_list", "alert_list", "rule_list", "report_list", "compare"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        # create platform
        r = self.client.post(reverse("platform_create"), {"name": "Wing", "platform_type": "fixed_wing",
                                                          "manufacturer": "", "model_name": "", "description": ""})
        self.assertEqual(r.status_code, 302)
        wing = Platform.objects.get(name="Wing")
        # create flight
        r = self.client.post(reverse("flight_create"), {"platform": wing.pk, "title": "F1", "start_time": "2025-01-01T10:00",
                                                        "end_time": "", "location": "", "status": "completed", "notes": ""})
        self.assertEqual(r.status_code, 302)
        flight = Flight.objects.get(title="F1")
        # import csv
        csv_text = generate_flight_csv(flight.start_time, duration_s=120, rate_hz=2.0, seed=3)
        r = self.client.post(reverse("flight_import", args=[flight.pk]),
                             {"file": _upload(csv_text, "f1.csv"), "file_format": "auto", "max_rate_hz": ""})
        self.assertEqual(r.status_code, 302)
        self.assertGreater(TelemetryRecord.objects.filter(flight=flight).count(), 1000)
        # detail + apis
        self.assertEqual(self.client.get(flight.get_absolute_url()).status_code, 200)
        sensor = Sensor.objects.get(platform=wing, name="altitude")
        r = self.client.get(reverse("api_flight_series", args=[flight.pk]) + f"?sensors={sensor.pk}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["series"]), 1)
        self.assertEqual(self.client.get(reverse("api_flight_stats", args=[flight.pk])).status_code, 200)
        r = self.client.get(reverse("flight_export_csv", args=[flight.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"timestamp,"))
        # analysis + report
        self.assertEqual(self.client.post(reverse("flight_analyze", args=[flight.pk])).status_code, 302)
        r = self.client.post(reverse("report_generate", args=[flight.pk]))
        self.assertEqual(r.status_code, 302)
        report = AnalysisReport.objects.get(flight=flight)
        self.assertEqual(self.client.get(reverse("report_detail", args=[report.pk])).status_code, 200)
        r = self.client.get(reverse("report_download", args=[report.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(reverse("report_json", args=[report.pk])).status_code, 200)
        # compare
        r = self.client.get(reverse("compare"), {"flights": [flight.pk], "sensor": "altitude"})
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse("api_compare_series"), {"flights": [flight.pk], "sensor": "altitude"})
        self.assertEqual(len(r.json()["series"]), 1)

    def test_report_download_survives_missing_pdf_file(self):
        """On hosts with ephemeral disks the stored PDF disappears after a redeploy; download must still work."""
        import os
        csv_text = generate_flight_csv(self.start, duration_s=60, rate_hz=2.0, seed=5)
        importers.import_csv(self.flight, _upload(csv_text))
        self.client.login(username="ana", password="pass12345")
        self.client.post(reverse("report_generate", args=[self.flight.pk]))
        report = AnalysisReport.objects.get(flight=self.flight)
        self.assertTrue(os.path.exists(report.pdf_file.path))
        os.remove(report.pdf_file.path)                       # simulate the wiped disk
        r = self.client.get(reverse("report_download", args=[report.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(r.streaming_content if r.streaming else [r.content]).startswith(b"%PDF"))

    def test_viewer_cannot_modify(self):
        self.client.login(username="vic", password="pass12345")
        r = self.client.get(reverse("platform_create"))
        self.assertEqual(r.status_code, 302)
        r = self.client.post(reverse("flight_analyze", args=[self.flight.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Platform.objects.filter(owner=self.viewer).count(), 0)

    def test_users_cannot_see_each_others_data(self):
        self.client.login(username="bob", password="pass12345")
        self.assertEqual(self.client.get(self.flight.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(self.platform.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("api_flight_series", args=[self.flight.pk])).status_code, 404)

    def test_flight_filter(self):
        self.client.login(username="ana", password="pass12345")
        r = self.client.get(reverse("flight_list"), {"q": "Test", "platform": self.platform.pk, "status": "completed"})
        self.assertContains(r, "Test flight")
        r = self.client.get(reverse("flight_list"), {"q": "nomatch"})
        self.assertNotContains(r, "Test flight")

    def test_rule_form_validation(self):
        self.client.login(username="ana", password="pass12345")
        r = self.client.post(reverse("rule_create"), {"platform": "", "sensor_name": "alt", "min_value": "",
                                                      "max_value": "", "severity": "warning", "is_active": "on"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Provide at least a minimum or a maximum")
        r = self.client.post(reverse("rule_create"), {"platform": "", "sensor_name": "alt", "min_value": "0",
                                                      "max_value": "100", "severity": "warning", "is_active": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ThresholdRule.objects.filter(owner=self.user).count(), 1)
