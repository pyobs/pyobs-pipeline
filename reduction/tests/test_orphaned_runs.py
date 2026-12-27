import datetime as dt
from io import StringIO
from unittest.mock import patch

from celery.signals import worker_init
from django.core.management import call_command
from django.test import TestCase

from pyobs_pipeline.celery_app import fail_orphaned_runs
from reduction.models import ReductionPeriod, Site
from reduction.period_actions import fail_orphaned_periods


class OrphanedRunsTests(TestCase):
    def setUp(self):
        site = Site.objects.create(name="S1", lat=0, lon=0, timezone="UTC")
        self.periods = {
            status: ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, day), status=status, logs="before")
            for day, (status, _) in enumerate(ReductionPeriod.STATUS_CHOICES, 1)
        }

    def test_only_running_periods_are_failed(self):
        self.assertEqual(fail_orphaned_periods(), 1)

        for status, period in self.periods.items():
            with self.subTest(status=status):
                period.refresh_from_db()
                if status == "RUNNING":
                    self.assertEqual(period.status, "FAILED")
                    self.assertTrue(period.logs.startswith("before\n[worker] The run was killed"))
                    self.assertIsNotNone(period.finished_at)
                else:
                    self.assertEqual((period.status, period.logs, period.finished_at), (status, "before", None))

    def test_connected_to_the_start_of_the_worker(self):
        # worker_init is sent before the worker accepts tasks
        self.assertIn(fail_orphaned_runs, [receiver() for _, receiver in worker_init.receivers if callable(receiver)])

    def test_check_idle(self):
        out = StringIO()
        with self.assertRaises(SystemExit) as busy:
            call_command("check_idle", stdout=out)
        self.assertEqual(busy.exception.code, 75)
        self.assertIn("S1 2026-08-03", out.getvalue())

        fail_orphaned_periods()
        call_command("check_idle", stdout=out)  # exit code 0
        self.assertIn("No reduction is running", out.getvalue())
