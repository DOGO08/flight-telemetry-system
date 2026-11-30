"""
Populate the database with a demo user, platforms, flights and synthetic telemetry.

    python manage.py seed_demo              # creates user demo / demo12345
    python manage.py seed_demo --reset      # deletes the demo user's data first
"""

from datetime import timedelta
from io import BytesIO
from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils import timezone

from telemetry.models import Flight, Platform, TelemetryImport, ThresholdRule, User
from telemetry.sample_data import generate_flight_csv
from telemetry.services import analysis, importers, reports


REAL_LOG_DIR = Path(__file__).resolve().parents[3] / "sample_data" / "real_px4"


class Command(BaseCommand):
    help = "Create demo data (user 'demo', password 'demo12345')."

    def _import_real_px4_logs(self, user, now):
        """Import the real PX4 ULog files shipped in sample_data/real_px4/ (downloaded from Flight Review)."""
        logs = sorted(REAL_LOG_DIR.glob("*.ulg"))
        if not logs:
            return
        platform = Platform.objects.create(
            owner=user, name="MICOAIR H743 Quad", platform_type="multirotor", manufacturer="MicoAir",
            model_name="H743 V2", description="Real PX4 v1.17 logs from Flight Review (no GPS fix in these flights).",
        )
        for i, path in enumerate(logs, start=1):
            flight = Flight.objects.create(
                platform=platform, created_by=user, title=f"Real PX4 flight #{i} ({path.stem.split('_')[-1]})",
                start_time=now - timedelta(days=i, hours=2), status="completed",
                notes=f"Real PX4 ULog '{path.name}' downloaded from review.px4.io.",
            )
            with open(path, "rb") as fh:
                result = importers.import_ulog(flight, fh, max_rate_hz=5.0)
            TelemetryImport.objects.create(
                flight=flight, user=user, file_name=path.name, file_format="ulg", status=result.status,
                total_rows=result.total_rows, accepted_records=result.accepted_records,
                rejected_rows=result.rejected_rows, log=result.log_text,
            )
            n_alerts = analysis.run_alert_detection(flight, user)
            self.stdout.write(f"  {flight.title}: {result.accepted_records} records, {n_alerts} alerts")

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing demo data first.")
        parser.add_argument("--username", default="demo")
        parser.add_argument("--password", default="demo12345")

    def handle(self, *args, **opts):
        user, created = User.objects.get_or_create(
            username=opts["username"],
            defaults=dict(first_name="Demo", last_name="Analyst", email="demo@example.com",
                          role=User.Role.ADMIN, organization="SUBU Flight Lab", is_staff=False),
        )
        if created or opts["reset"]:
            user.set_password(opts["password"])
            user.save()
        if opts["reset"]:
            user.platforms.all().delete()
            user.threshold_rules.all().delete()
            self.stdout.write("Existing demo data removed.")

        if user.platforms.exists():
            self.stdout.write(self.style.WARNING("Demo user already has platforms; use --reset to recreate."))
            return

        platforms = [
            Platform.objects.create(owner=user, name="Quad-X Alpha", platform_type="multirotor",
                                    manufacturer="Holybro", model_name="X500 V2", description="PX4 quadrotor test platform."),
            Platform.objects.create(owner=user, name="Talon FW-1", platform_type="fixed_wing",
                                    manufacturer="X-UAV", model_name="Talon", description="Fixed-wing survey aircraft."),
            Platform.objects.create(owner=user, name="Heli-R44 Sim", platform_type="helicopter",
                                    manufacturer="Robinson", model_name="R44 (simulated)", description="Simulated helicopter telemetry."),
        ]
        # Scoped to the 4S demo quad: the real MicoAir logs use a 2S pack and would raise false alarms.
        ThresholdRule.objects.create(owner=user, sensor_name="battery_voltage", min_value=14.0, severity="critical",
                                     platform=platforms[0])
        ThresholdRule.objects.create(owner=user, sensor_name="battery_remaining", min_value=20.0, severity="warning")
        ThresholdRule.objects.create(owner=user, sensor_name="altitude", max_value=300.0, severity="warning",
                                     platform=platforms[0])
        ThresholdRule.objects.create(owner=user, sensor_name="gps_satellites", min_value=6, severity="warning")

        now = timezone.now().replace(microsecond=0)
        plan = [
            (platforms[0], "Hover and position hold test", 14, 480, True),
            (platforms[0], "Waypoint mission A", 10, 720, False),
            (platforms[0], "Waypoint mission B (windy)", 6, 660, True),
            (platforms[1], "Survey grid – north field", 9, 1500, False),
            (platforms[1], "Endurance flight", 3, 2400, True),
            (platforms[2], "Autorotation practice", 7, 900, False),
            (platforms[2], "Cross-country leg", 1, 1800, False),
        ]
        for i, (platform, title, days_ago, duration, anomalies) in enumerate(plan):
            start = now - timedelta(days=days_ago, hours=i % 5, minutes=17 * i)
            flight = Flight.objects.create(platform=platform, created_by=user, title=title, start_time=start,
                                           location="Sivas, TR", status="completed",
                                           notes="Synthetic demo flight generated by seed_demo.")
            csv_text = generate_flight_csv(start, duration_s=duration, rate_hz=2.0,
                                           profile=platform.platform_type, seed=100 + i, inject_anomalies=anomalies)
            upload = BytesIO(csv_text.encode())
            upload.name = f"{title.lower().replace(' ', '_')}.csv"
            result = importers.import_csv(flight, upload)
            TelemetryImport.objects.create(
                flight=flight, user=user, file_name=upload.name, file_format="csv", status=result.status,
                total_rows=result.total_rows, accepted_records=result.accepted_records,
                rejected_rows=result.rejected_rows, log=result.log_text,
            )
            n_alerts = analysis.run_alert_detection(flight, user)
            if i % 2 == 0:
                reports.generate_report(flight, user)
            self.stdout.write(f"  {flight.title}: {result.accepted_records} records, {n_alerts} alerts")

        self._import_real_px4_logs(user, now)

        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready. Sign in with '{opts['username']}' / '{opts['password']}'."
        ))
