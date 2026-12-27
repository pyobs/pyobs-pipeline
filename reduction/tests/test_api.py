"""The app's read-only API: who gets in, what a token opens, and what the answers hold.

`authenticate_bearer` itself (signatures, expiry, audience, groups) is tested in pyobs-auth, so it is
replaced here: these tests are about what the pipeline does with its answer.
"""

import datetime as dt
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import get_resolver
from pyobs_auth.bearer import BearerError

from reduction.api import log_tail, warning_lines
from reduction.middleware import BEARER_ALLOWED_URL_NAMES
from reduction.models import Pipeline, ReductionPeriod, Site, SitePipeline

KEYCLOAK = {
    "SERVER_URL": "https://keycloak.invalid",
    "REALM": "pyobs",
    "CLIENT_ID": "pipeline",
    "USER_RESOLVER": "pyobs_pipeline.authentication.keycloak.resolve_user",
}
AUTH = {"HTTP_AUTHORIZATION": "Bearer some-token"}
AUTHENTICATE = "reduction.middleware.authenticate_bearer"
SECRET = "archive-secret-0815"
NEXT = dt.datetime(2026, 12, 27, 15, 20, tzinfo=dt.timezone.utc)
UTC = dt.timezone.utc


def _progress(ok=3, failed=1):
    items = [{"index": i, "filename": f"ok{i}.fits", "status": "ok", "error": None} for i in range(ok)]
    items += [{"index": ok + i, "filename": f"bad{i}.fits", "status": "error", "error": "no WCS"} for i in range(failed)]
    calib = {"image_type": "bias", "instrument": "gf01", "binning": "1x1", "filter": None, "filename": "b.fits", "exptime": 0}
    return {
        "calibs": [{**calib, "check": "level 3 above median", "deviates": True}, calib],
        "rejected": [{"filename": "r.fits", "reason": "level", "action": "marked invalid"}],
        "frames": {"total": 6, "items": items},
    }


@override_settings(PYOBS_AUTH=KEYCLOAK)
class ApiTestCase(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="MONET North", siteid="monetn", lat=30.67, lon=-104.02, timezone="America/Chicago")
        pipeline = Pipeline.objects.create(name="p", period_config={"token": SECRET})
        config = {"class": "pyobs.robotic.utils.archive.PyobsArchive", "url": "https://a.invalid", "token": SECRET}
        SitePipeline.objects.create(
            site=self.site, pipeline=pipeline, input_type="archive", input_config=config, output_type="archive", output_config=config
        )
        self.old = self.period(24, status="FAILED", logs="old")
        self.night = self.period(
            24,
            status="COMPLETED_WITH_ERRORS",
            progress=_progress(),
            logs="2026-12-25 15:00:00,000 INFO a: fine\n2026-12-25 15:00:01,000 WARNING a: hm",
            started_at=dt.datetime(2026, 12, 25, 15, 0, tzinfo=UTC),
            finished_at=dt.datetime(2026, 12, 25, 16, 0, tzinfo=UTC),
            task_id="task-4711",
        )
        self.pending = self.period(25)
        for patcher in (
            patch(AUTHENTICATE, return_value=(User.objects.create(username="alice"), {"sub": "alice"})),
            patch("reduction.api.get_next_turnover", return_value=NEXT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def period(self, day, site=None, **fields):
        return ReductionPeriod.objects.create(site=site or self.site, date=dt.date(2026, 12, day), **fields)

    def get(self, url, status=200):
        response = self.client.get(url, **AUTH)
        self.assertEqual(response.status_code, status, response.content[:200])
        return response.json()


class AccessTests(ApiTestCase):
    def urls(self):
        return ["/api/periods/?site=monetn", f"/api/periods/{self.night.pk}/", f"/api/periods/{self.night.pk}/log/"]

    def test_app_info_is_public_and_ignores_a_stale_token(self):
        expected = {"api_version": 1, "bearer": True, "features": ["periods", "log"]}
        self.assertEqual(self.client.get("/api/app/").json(), expected)
        with patch(AUTHENTICATE, side_effect=BearerError("expired", 401)):
            self.assertEqual(self.get("/api/app/"), expected)
        with override_settings(PYOBS_AUTH={**KEYCLOAK, "SERVER_URL": ""}):
            self.assertFalse(self.client.get("/api/app/").json()["bearer"])

    def test_without_a_login_the_answer_is_a_401_not_the_login_page(self):
        for url in [*self.urls(), "/api/", "/api/nothing/"]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 401, url)
            self.assertEqual(response["WWW-Authenticate"], "Bearer")
            self.assertIn("error", response.json())

    def test_a_token_and_a_session_both_work(self):
        for url in self.urls():
            self.get(url)
        self.client.force_login(User.objects.get(username="alice"))
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_a_refused_token_does_not_fall_back_to_the_session(self):
        self.client.force_login(User.objects.get(username="alice"))
        cases = [
            ({"side_effect": BearerError("expired", 401)}, 401),
            ({"side_effect": BearerError("not in the group", 403)}, 403),
            ({"return_value": None}, 401),
            ({"side_effect": OSError("keycloak is down")}, 503),
        ]
        for answer, status in cases:
            with self.subTest(status=status), patch(AUTHENTICATE, **answer):
                for url in self.urls():
                    self.get(url, status)

    def test_without_keycloak_a_token_opens_nothing(self):
        with override_settings(PYOBS_AUTH={**KEYCLOAK, "SERVER_URL": ""}):
            self.get(self.urls()[0], 401)

    def test_a_token_opens_only_the_reading_api(self):
        """Every other page and action of the site, taken from the URL configuration itself."""
        client = Client(enforce_csrf_checks=True)
        examples = {"pk": self.night.pk, "name": "MONET North", "step_id": 1}
        checked = 0
        for name, (possibilities, *_rest) in get_resolver("reduction.urls").reverse_dict.items():
            if not isinstance(name, str) or name in BEARER_ALLOWED_URL_NAMES or name == "api_app":
                continue
            pattern, params = possibilities[0]
            url = "/" + pattern % {p: examples[p] for p in params}
            for method in ("get", "post"):
                self.assertEqual(getattr(client, method)(url, **AUTH).status_code, 403, f"{method} {url}")
            checked += 1
        self.assertGreater(checked, 15)
        self.assertEqual(client.get("/login/", **AUTH).status_code, 403)
        self.assertEqual(ReductionPeriod.objects.count(), 3)

    def test_reading_only(self):
        for url in self.urls():
            for method in ("post", "put", "patch", "delete"):
                self.assertEqual(getattr(self.client, method)(url, **AUTH).status_code, 405, f"{method} {url}")

    def test_no_answer_holds_a_config_or_task_id(self):
        for url in self.urls():
            text = json.dumps(self.get(url))
            for word in (SECRET, "a.invalid", "config", "task-4711", "task_id"):
                self.assertNotIn(word, text, url)


class PeriodListTests(ApiTestCase):
    def test_latest_attempt_per_night_newest_first_with_counts(self):
        data = self.get("/api/periods/?site=monetn")
        self.assertEqual(data["site"], {"site": "monetn", "name": "MONET North", "enabled": True, "next_run": NEXT.isoformat()})
        self.assertEqual(data["count"], 2)
        self.assertEqual([p["id"] for p in data["results"]], [self.pending.pk, self.night.pk])
        self.assertEqual(
            data["results"][1],
            {
                "id": self.night.pk,
                "date": "2026-12-24",
                "status": "COMPLETED_WITH_ERRORS",
                "started_at": "2026-12-25T15:00:00+00:00",
                "finished_at": "2026-12-25T16:00:00+00:00",
                "frames": {"total": 6, "done": 4, "failed": 1},
                "masters": 2,
                "deviating": 1,
                "rejected": 1,
            },
        )
        # never dispatched: an empty `progress`
        self.assertEqual(data["results"][0]["frames"], {"total": 0, "done": 0, "failed": 0})

    def test_only_the_site_that_was_asked_for(self):
        other = Site.objects.create(name="South", lat=0, lon=0, timezone="UTC", enabled=False)
        self.period(20, site=other)
        # without a site code the name counts, and a switched off site has no next run
        data = self.get("/api/periods/?site=South")
        self.assertEqual((data["count"], data["site"]["enabled"], data["site"]["next_run"]), (1, False, None))
        # the name of a site with a code is not its code
        for query in ("?site=MONET%20North", "?site=nowhere", "?site=", ""):
            self.assertEqual(self.get(f"/api/periods/{query}", 404), {"error": "Unknown site"})

    def test_paging(self):
        for day in range(1, 11):
            self.period(day)
        ids = [p["date"][-2:] for p in self.get("/api/periods/?site=monetn&limit=3&offset=2")["results"]]
        self.assertEqual(ids, ["10", "09", "08"])
        for query, number in (("limit=0", 1), ("limit=-5", 1), ("limit=x", 12), ("limit=9999", 12), ("offset=-3", 12), ("offset=50", 0)):
            self.assertEqual(len(self.get(f"/api/periods/?site=monetn&{query}")["results"]), number, query)

    def test_a_next_run_that_can_not_be_calculated_does_not_hide_the_nights(self):
        with patch("reduction.api.get_next_turnover", side_effect=ValueError("sun never rises")), self.assertLogs("reduction.api"):
            data = self.get("/api/periods/?site=monetn")
        self.assertIsNone(data["site"]["next_run"])
        self.assertEqual(data["count"], 2)

    def test_the_logs_are_not_read_and_the_number_of_queries_is_fixed(self):
        with self.assertNumQueries(3) as queries:
            self.get("/api/periods/?site=monetn")
        self.assertFalse([q for q in queries.captured_queries if '"logs"' in q["sql"]])


class PeriodTests(ApiTestCase):
    def test_what_needs_a_look_in_full_the_rest_as_numbers(self):
        data = self.get(f"/api/periods/{self.night.pk}/")
        self.assertEqual((data["site"], data["frames"]), ("monetn", {"total": 6, "done": 4, "failed": 1}))
        self.assertEqual(data["failed_frames"], [{"filename": "bad0.fits", "error": "no WCS"}])
        self.assertEqual(data["rejected_frames"], [{"filename": "r.fits", "reason": "level", "action": "marked invalid"}])
        self.assertEqual([(c["check"], c["deviates"]) for c in data["calibs"]], [("level 3 above median", True), (None, None)])
        self.assertEqual([(a["id"], a["status"]) for a in data["attempts"]], [(self.old.pk, "FAILED")])
        self.assertNotIn("ok0.fits", json.dumps(data))

    def test_unknown_or_never_run(self):
        self.get("/api/periods/99999/", 404)
        self.get("/api/periods/99999/log/", 404)
        self.assertEqual(self.get(f"/api/periods/{self.pending.pk}/")["calibs"], [])

    def test_a_large_night_stays_small(self):
        self.night.progress = _progress(ok=1500, failed=2)
        self.night.logs = "\n".join(f"2026-12-25 15:00:00,000 INFO a: line {i} {'x' * 150}" for i in range(5000))
        self.night.save()
        self.assertGreater(len(self.night.logs), 900_000)
        for url, size in ((f"/api/periods/{self.night.pk}/", 2_000), ("/api/periods/?site=monetn", 1_500), (f"/api/periods/{self.night.pk}/log/", 215_000)):
            self.assertLess(len(json.dumps(self.get(url))), size, url)

    def test_log(self):
        url = f"/api/periods/{self.night.pk}/log/"
        self.assertEqual(
            self.get(url),
            {"status": "COMPLETED_WITH_ERRORS", "log": self.night.logs, "size": len(self.night.logs), "truncated": False},
        )
        self.assertEqual(self.get(f"{url}?level=warning")["log"], "2026-12-25 15:00:01,000 WARNING a: hm")
        self.assertEqual(self.get(f"/api/periods/{self.pending.pk}/log/")["log"], "")


class LogTextTests(SimpleTestCase):
    def test_warnings_keep_the_lines_that_belong_to_them(self):
        stamp = "2026-12-25 15:00:00,000"
        kept = [f"{stamp} ERROR a: broken", "Traceback (most recent call last):", "  File x", "ValueError: no"]
        end = [f"{stamp} WARNING a: hm", "Traceback (most recent call last):", "KeyError: 1", "[worker] The run was terminated.", "[manual] Cancelled by operator (stop)."]
        text = "\n".join([f"{stamp} INFO a: fine", "  more of it", *kept, f"{stamp} INFO a: a WARNING in the text", "  more", *end])
        self.assertEqual(warning_lines(text), "\n".join(kept + end))
        # the traceback reduce_period adds by itself follows whatever was logged last
        self.assertEqual(warning_lines(f"{stamp} INFO a: fine\nTraceback (most recent call last):\nX: y"), "Traceback (most recent call last):\nX: y")
        self.assertEqual(warning_lines(""), "")

    def test_tail_begins_with_a_line(self):
        text = "first\nsecond\nthird"
        self.assertEqual(log_tail(text, 100), text)
        self.assertEqual(log_tail(text, 12), "second\nthird")
        self.assertEqual(log_tail(text, 11), "third")
        self.assertEqual(log_tail("x" * 50, 10), "x" * 10)
