import datetime as dt
import json
import re
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from reduction.models import Pipeline, PipelineStep, ReductionPeriod, Site, SitePipeline

TEST_PASSWORD_HASH = make_password("testpass")
PROD_HOST = "pipeline.monet.uni-goettingen.de"


@override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
class AuthenticatedTestCase(TestCase):
    def setUp(self):
        self.client.post(reverse("login"), {"username": "admin", "password": "testpass", "next": "/"})


class LoginRequiredTests(TestCase):
    @override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
    def test_dashboard_redirects_when_not_logged_in(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/"))

    @override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
    def test_login_then_dashboard(self):
        self.client.post(reverse("login"), {"username": "admin", "password": "testpass", "next": "/"})
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)

    @override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
    def test_wrong_password_rejected(self):
        response = self.client.post(reverse("login"), {"username": "admin", "password": "wrong", "next": "/"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid username or password")


@override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
class LoginNextTests(TestCase):
    def test_login_only_redirects_to_local_targets(self):
        for next_url, expected in [
            ("/periods/?page=2&q=a", "/periods/?page=2&q=a"),
            ("", "/"),
            ("https://evil.example.org/", "/"),
            ("//evil.example.org/", "/"),
            ("/\\evil.example.org/", "/"),
        ]:
            with self.subTest(next_url):
                response = self.client.post(
                    reverse("login"), {"username": "admin", "password": "testpass", "next": next_url}
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], expected)


class LoginCsrfOriginTests(TestCase):
    """Regression test for the prod login failure: served behind a TLS-terminating
    proxy, the browser posts with `Origin: https://<host>` while Django sees plain
    http, so the CSRF Origin check rejects the POST with 403 unless the real origin
    is in CSRF_TRUSTED_ORIGINS. See README "Serving over HTTPS"."""

    def _login_post(self, origin):
        client = Client(enforce_csrf_checks=True)
        page = client.get(reverse("login"), HTTP_HOST=PROD_HOST)
        self.assertEqual(page.status_code, 200)
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode())
        self.assertIsNotNone(match)
        return client.post(
            reverse("login"),
            {
                "username": "admin",
                "password": "testpass",
                "next": "/",
                "csrfmiddlewaretoken": match.group(1),
            },
            HTTP_HOST=PROD_HOST,
            HTTP_ORIGIN=origin,
        )

    @override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
    def test_https_origin_rejected_when_not_trusted(self):
        # Prod before the fix: browser on https, gunicorn on http, nothing trusted.
        self.assertEqual(self._login_post(f"https://{PROD_HOST}").status_code, 403)

    @override_settings(
        ADMIN_USERNAME="admin",
        ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH,
        CSRF_TRUSTED_ORIGINS=[f"https://{PROD_HOST}"],
    )
    def test_https_origin_accepted_when_trusted(self):
        # Prod after the fix: CSRF_TRUSTED_ORIGINS covers the browser's real origin.
        self.assertEqual(self._login_post(f"https://{PROD_HOST}").status_code, 302)

    @override_settings(ADMIN_USERNAME="admin", ADMIN_PASSWORD_HASH=TEST_PASSWORD_HASH)
    def test_same_scheme_origin_accepted(self):
        # Plain-http same-origin POST (local dev / direct :8000 access) still works.
        self.assertEqual(self._login_post(f"http://{PROD_HOST}").status_code, 302)


class SiteViewTests(AuthenticatedTestCase):
    def test_add_edit_delete_flow(self):
        response = self.client.post(
            reverse("site_add"),
            {
                "name": "S1",
                "lat": 51.5,
                "lon": 9.9,
                "timezone": "Europe/Berlin",
                "enabled": "on",
                "trigger_type": "sunrise",
                "delay_hours": 3.0,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Site.objects.filter(name="S1").exists())

        response = self.client.get(reverse("site_detail", args=["S1"]))
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse("site_edit", args=["S1"]),
            {
                "name": "S1",
                "lat": 52.0,
                "lon": 10.0,
                "timezone": "Europe/Berlin",
                "trigger_type": "fixed_time",
                "delay_hours": 3.0,
                "trigger_time": "22:00",
            },
        )
        self.assertEqual(response.status_code, 302)
        site = Site.objects.get(name="S1")
        self.assertEqual(site.trigger_type, "fixed_time")
        self.assertFalse(site.enabled)  # checkbox omitted on edit POST -> False

        response = self.client.post(reverse("site_delete", args=["S1"]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Site.objects.filter(name="S1").exists())

    def test_add_rejects_slash_in_name(self):
        response = self.client.post(
            reverse("site_add"),
            {"name": "MONET/S", "lat": 0, "lon": 0, "timezone": "UTC", "trigger_type": "sunrise", "delay_hours": 3.0},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Site.objects.filter(name="MONET/S").exists())

    def test_site_pipeline_assignment_form_local(self):
        site = Site.objects.create(name="S1", lat=0, lon=0, timezone="UTC")
        pipeline = Pipeline.objects.create(name="P1")
        response = self.client.post(
            reverse("site_detail", args=["S1"]),
            {
                "pipeline": pipeline.pk,
                "input_type": "local",
                "input_path": "/data/raw",
                "output_type": "local",
                "output_path": "/data/reduced",
            },
        )
        self.assertEqual(response.status_code, 302)
        assignment = SitePipeline.objects.get(site=site, pipeline=pipeline)
        self.assertEqual(assignment.input_config, {"path": "/data/raw"})
        self.assertEqual(assignment.output_config, {"path": "/data/reduced"})

    def test_site_pipeline_assignment_form_archive(self):
        site = Site.objects.create(name="S1", lat=0, lon=0, timezone="UTC")
        pipeline = Pipeline.objects.create(name="P1")
        response = self.client.post(
            reverse("site_detail", args=["S1"]),
            {
                "pipeline": pipeline.pk,
                "input_type": "archive",
                "input_url": "http://archive.example.org",
                "input_token": "secret",
                "output_type": "archive",
                "output_url": "http://archive.example.org",
                "output_token": "secret",
            },
        )
        self.assertEqual(response.status_code, 302)
        assignment = SitePipeline.objects.get(site=site, pipeline=pipeline)
        self.assertEqual(
            assignment.input_config,
            {"class": "pyobs.robotic.utils.archive.PyobsArchive", "url": "http://archive.example.org", "token": "secret"},
        )

    def test_site_pipeline_assignment_form_missing_required_field(self):
        site = Site.objects.create(name="S1", lat=0, lon=0, timezone="UTC")
        pipeline = Pipeline.objects.create(name="P1")
        response = self.client.post(
            reverse("site_detail", args=["S1"]),
            {"pipeline": pipeline.pk, "input_type": "local", "output_type": "local", "output_path": "/data/reduced"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Required for a local directory")
        self.assertFalse(SitePipeline.objects.filter(site=site).exists())

    def test_site_pipeline_assignment_updates_existing(self):
        site = Site.objects.create(name="S1", lat=0, lon=0, timezone="UTC")
        pipeline = Pipeline.objects.create(name="P1")
        SitePipeline.objects.create(
            site=site, pipeline=pipeline, input_type="local", input_config={"path": "/old"},
            output_type="local", output_config={"path": "/old-out"},
        )
        self.client.post(
            reverse("site_detail", args=["S1"]),
            {
                "pipeline": pipeline.pk,
                "input_type": "local",
                "input_path": "/new",
                "output_type": "local",
                "output_path": "/new-out",
            },
        )
        self.assertEqual(SitePipeline.objects.filter(site=site).count(), 1)
        assignment = SitePipeline.objects.get(site=site)
        self.assertEqual(assignment.input_config, {"path": "/new"})


class PipelineBuilderViewTests(AuthenticatedTestCase):
    def test_add_configure_reorder_delete_step(self):
        response = self.client.post(reverse("pipeline_add"), {"name": "P1", "description": "", "period_config": "{}"})
        self.assertEqual(response.status_code, 302)
        pipeline = Pipeline.objects.get(name="P1")

        response = self.client.post(
            reverse("pipeline_step_add", args=["P1"]), {"step_class": "pyobs.images.processors.image.Flip"}
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            reverse("pipeline_step_add", args=["P1"]), {"custom_step_class": "pyobs.images.processors.image.SoftBin"}
        )
        self.assertEqual(response.status_code, 302)
        steps = list(pipeline.steps.all())
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0].order, 0)
        self.assertEqual(steps[1].order, 1)

        flip = steps[0]
        response = self.client.post(
            reverse("pipeline_step_config", args=["P1", flip.pk]), {"field_flip_x": "on"}
        )
        self.assertEqual(response.status_code, 302)
        flip.refresh_from_db()
        self.assertEqual(flip.config, {"flip_x": True, "flip_y": False})

        response = self.client.post(
            reverse("pipeline_step_reorder", args=["P1"]),
            data=json.dumps({"order": [steps[1].pk, steps[0].pk]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        steps[1].refresh_from_db()
        steps[0].refresh_from_db()
        self.assertEqual(steps[1].order, 0)
        self.assertEqual(steps[0].order, 1)

        response = self.client.post(reverse("pipeline_step_delete", args=["P1", flip.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(pipeline.steps.count(), 1)

    def test_add_step_rejects_unimportable_class(self):
        self.client.post(reverse("pipeline_add"), {"name": "P1", "description": "", "period_config": "{}"})
        response = self.client.post(
            reverse("pipeline_step_add", args=["P1"]), {"custom_step_class": "pyobs.does.not.Exist"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Pipeline.objects.get(name="P1").steps.count(), 0)


class PeriodViewTests(AuthenticatedTestCase):
    def _make_site_with_pipeline(self, name="S1", enabled=True):
        site = Site.objects.create(name=name, lat=0, lon=0, timezone="UTC", enabled=enabled)
        pipeline = Pipeline.objects.create(name=f"P-{name}")
        PipelineStep.objects.create(pipeline=pipeline, order=0, step_class="pyobs.images.processors.image.Flip")
        SitePipeline.objects.create(
            site=site,
            pipeline=pipeline,
            input_type="local",
            input_config={"path": "/tmp/a"},
            output_type="local",
            output_config={"path": "/tmp/b"},
        )
        return site

    def test_period_list_filters(self):
        site = self._make_site_with_pipeline()
        ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="COMPLETED")
        ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 2), status="FAILED")

        response = self.client.get(reverse("period_list"), {"status": "FAILED"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["periods"].values_list("status", flat=True)), ["FAILED"])

    def test_period_list_hides_older_periods_for_same_date_by_default(self):
        site = self._make_site_with_pipeline()
        old = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="FAILED")
        latest = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="COMPLETED")
        assert latest.pk > old.pk

        response = self.client.get(reverse("period_list"))
        self.assertEqual(list(response.context["periods"].values_list("pk", flat=True)), [latest.pk])

    def test_period_list_history_shows_all_periods_for_same_date(self):
        site = self._make_site_with_pipeline()
        old = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="FAILED")
        latest = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="COMPLETED")

        response = self.client.get(reverse("period_list"), {"history": "1"})
        self.assertCountEqual(
            response.context["periods"].values_list("pk", flat=True), [old.pk, latest.pk]
        )

    def test_dashboard_collapses_to_latest_period_per_site_and_date(self):
        site = self._make_site_with_pipeline()
        old = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="FAILED")
        latest = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="COMPLETED")

        response = self.client.get(reverse("dashboard"))
        self.assertEqual(
            list(response.context["recent_periods"].values_list("pk", flat=True)), [latest.pk]
        )
        self.assertNotIn(old.pk, [p.pk for p in response.context["recent_periods"]])

        card = next(c for c in response.context["site_cards"] if c["site"].pk == site.pk)
        self.assertEqual(card["last_period"].pk, latest.pk)

    def test_period_detail_lists_history_for_same_site_and_date(self):
        site = self._make_site_with_pipeline()
        old = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="FAILED")
        latest = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="COMPLETED")

        response = self.client.get(reverse("period_detail", args=[latest.pk]))
        self.assertEqual(list(response.context["history"].values_list("pk", flat=True)), [old.pk])

        response = self.client.get(reverse("period_detail", args=[old.pk]))
        self.assertEqual(list(response.context["history"].values_list("pk", flat=True)), [latest.pk])

    @patch("reduction.period_actions.reduce_period.delay")
    def test_start_on_enabled_site(self, mock_delay):
        mock_delay.return_value.id = "task-123"
        site = self._make_site_with_pipeline(enabled=True)
        period = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="PENDING")

        response = self.client.post(reverse("period_start", args=[period.pk]))
        self.assertEqual(response.status_code, 302)
        period.refresh_from_db()
        self.assertEqual(period.status, "QUEUED")
        self.assertEqual(period.task_id, "task-123")
        mock_delay.assert_called_once_with(site.id, period.id)

    @patch("reduction.period_actions.reduce_period.delay")
    def test_start_on_disabled_site_still_works_manually(self, mock_delay):
        mock_delay.return_value.id = "task-456"
        site = self._make_site_with_pipeline(enabled=False)
        period = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="PENDING")

        response = self.client.post(reverse("period_start", args=[period.pk]))
        self.assertEqual(response.status_code, 302)
        period.refresh_from_db()
        self.assertEqual(period.status, "QUEUED")
        mock_delay.assert_called_once()

    def test_start_rejected_when_conflicting_period_active(self):
        site = self._make_site_with_pipeline()
        ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="RUNNING")
        pending = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="PENDING")

        response = self.client.post(reverse("period_start", args=[pending.pk]))
        self.assertEqual(response.status_code, 400)
        pending.refresh_from_db()
        self.assertEqual(pending.status, "PENDING")

    @patch("reduction.period_actions.AsyncResult")
    def test_stop_revokes_and_cancels(self, mock_async_result):
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(
            site=site, date=dt.date(2026, 8, 1), status="RUNNING", task_id="task-789"
        )
        response = self.client.post(reverse("period_stop", args=[period.pk]))
        self.assertEqual(response.status_code, 302)
        mock_async_result.assert_called_once_with("task-789")
        mock_async_result.return_value.revoke.assert_called_once_with(terminate=True)
        period.refresh_from_db()
        self.assertEqual(period.status, "CANCELLED")
        self.assertIn("Cancelled by operator", period.logs)

    def test_stop_rejected_when_not_running(self):
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="PENDING")
        response = self.client.post(reverse("period_stop", args=[period.pk]))
        self.assertEqual(response.status_code, 400)

    def test_reset_cancels_stuck_period_without_revoke(self):
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(
            site=site, date=dt.date(2026, 8, 1), status="QUEUED", task_id="orphaned"
        )
        with patch("reduction.period_actions.AsyncResult") as mock_async_result:
            response = self.client.post(reverse("period_reset", args=[period.pk]))
            mock_async_result.assert_not_called()
        self.assertEqual(response.status_code, 302)
        period.refresh_from_db()
        self.assertEqual(period.status, "CANCELLED")

    @patch("reduction.period_actions.reduce_period.delay")
    def test_restart_creates_fresh_row_for_same_site_date(self, mock_delay):
        mock_delay.return_value.id = "new-task"
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(
            site=site, date=dt.date(2026, 8, 1), status="RUNNING", task_id="old-task"
        )
        with patch("reduction.period_actions.AsyncResult"):
            response = self.client.post(reverse("period_restart", args=[period.pk]))
        self.assertEqual(response.status_code, 302)

        period.refresh_from_db()
        self.assertEqual(period.status, "CANCELLED")
        new_period = ReductionPeriod.objects.exclude(pk=period.pk).get(site=site, date=dt.date(2026, 8, 1))
        self.assertEqual(new_period.status, "QUEUED")
        self.assertEqual(ReductionPeriod.objects.filter(site=site, date=dt.date(2026, 8, 1)).count(), 2)

    def test_status_api_returns_json(self):
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="RUNNING", logs="line1")
        response = self.client.get(reverse("period_status_api", args=[period.pk]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "RUNNING")
        self.assertEqual(data["logs"], "line1")

    def test_status_api_returns_progress(self):
        site = self._make_site_with_pipeline()
        progress = {"calibs": [{"filename": "bias.fits"}], "frames": {"total": 2, "items": [{"filename": "a"}]}}
        period = ReductionPeriod.objects.create(
            site=site, date=dt.date(2026, 8, 1), status="RUNNING", progress=progress
        )
        response = self.client.get(reverse("period_status_api", args=[period.pk]))
        self.assertEqual(response.json()["progress"], progress)

    def test_period_detail_computes_frames_percent(self):
        site = self._make_site_with_pipeline()
        progress = {"calibs": [], "frames": {"total": 4, "items": [{"filename": "a"}, {"filename": "b"}]}}
        period = ReductionPeriod.objects.create(
            site=site, date=dt.date(2026, 8, 1), status="RUNNING", progress=progress
        )
        response = self.client.get(reverse("period_detail", args=[period.pk]))
        self.assertEqual(response.context["frames_done"], 2)
        self.assertEqual(response.context["frames_total"], 4)
        self.assertEqual(response.context["frames_percent"], 50)

    def test_period_detail_highlights_deviating_masters(self):
        progress = {
            "calibs": [
                {"filename": "old.fits"},
                {"filename": "bias.fits", "check": "level 17 ADU: ok", "deviates": False},
                {"filename": "flat.fits", "check": "change +1%: DEVIATES", "deviates": True},
            ]
        }
        period = ReductionPeriod.objects.create(
            site=self._make_site_with_pipeline(), date=dt.date(2026, 8, 1), status="COMPLETED", progress=progress
        )

        response = self.client.get(reverse("period_detail", args=[period.pk]))

        self.assertContains(response, "level 17 ADU: ok")
        self.assertContains(response, "change +1%: DEVIATES")
        self.assertContains(response, '<span class="badge text-bg-warning">check</span>', count=1)

    def test_period_detail_frames_percent_zero_when_no_progress_yet(self):
        site = self._make_site_with_pipeline()
        period = ReductionPeriod.objects.create(site=site, date=dt.date(2026, 8, 1), status="PENDING")
        response = self.client.get(reverse("period_detail", args=[period.pk]))
        self.assertEqual(response.context["frames_percent"], 0)
