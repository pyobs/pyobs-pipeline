"""Read-only JSON API for the pyobs app (pyobs-web-client), with a Keycloak access token or a session.

Never returns a site's input/output config, a pipeline's config or a task id: the first two can hold
archive tokens. The answers are built key by key for that reason, not serialized from the models.
See specs/plans/2026-12-27-reduction-in-app.md in the pyobs-web-client repo.
"""

from __future__ import annotations

import logging
import re

from django.http import JsonResponse
from django.views.decorators.http import require_GET
from pyobs_auth.settings import keycloak_configured

from reduction.models import ReductionPeriod, Site
from reduction.turnover import get_next_turnover
from reduction.views import latest_periods

_logger = logging.getLogger(__name__)

# Bump when a response the app reads changes incompatibly. Phones update late.
APP_API_VERSION = 1

DEFAULT_LIMIT = 30
MAX_LIMIT = 100

# A night has up to 800 kB of log, too much for a phone in one piece.
MAX_LOG_CHARS = 200_000
# As written by reduction.tasks.reduce_period: "2026-12-26 13:52:23,187 INFO pyobs...: text".
_LOG_RECORD = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ([A-Z]+) ")
_WARNING_LEVELS = frozenset({"WARNING", "ERROR", "CRITICAL"})


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _int_param(request, name: str, default: int, low: int, high: int | None = None) -> int:
    try:
        value = int(request.GET.get(name, default))
    except ValueError:
        return default
    value = max(low, value)
    return value if high is None else min(value, high)


def _find_site(code: str) -> Site | None:
    """By the archive's site code; by name for a site without one, as in reduce_period."""
    site = Site.objects.filter(siteid=code).order_by("-enabled", "pk").first() if code else None
    return site or Site.objects.filter(siteid="", name=code).first()


def _next_run(site: Site) -> str | None:
    if not site.enabled:
        return None
    try:
        return get_next_turnover(site).isoformat()
    except Exception:
        # e.g. no sunrise at that latitude: the nights are still worth showing
        _logger.exception("Could not calculate the next run of %s", site.name)
        return None


def _site_json(site: Site) -> dict:
    return {"site": site.siteid or site.name, "name": site.name, "enabled": site.enabled, "next_run": _next_run(site)}


def _period_json(period: ReductionPeriod) -> dict:
    """One attempt, with counts instead of the lists in `progress`."""
    progress = period.progress or {}
    frames = progress.get("frames", {})
    items = frames.get("items", [])
    calibs = progress.get("calibs", [])
    return {
        "id": period.pk,
        "date": period.date.isoformat(),
        "status": period.status,
        "started_at": _iso(period.started_at),
        "finished_at": _iso(period.finished_at),
        "frames": {
            "total": frames.get("total", 0),
            "done": len(items),
            "failed": sum(item.get("status") != "ok" for item in items),
        },
        "masters": len(calibs),
        "deviating": sum(bool(calib.get("deviates")) for calib in calibs),
        "rejected": len(progress.get("rejected", [])),
    }


def warning_lines(text: str) -> str:
    """The warnings and errors of a log, with the lines that belong to them.

    Lines without a time and level are part of the record before (a traceback logged with it), except
    for what reduce_period and period_actions add on their own: the final traceback, "[manual]" and
    "[worker]" notes.
    """
    kept = []
    keep = False
    for line in text.splitlines():
        if record := _LOG_RECORD.match(line):
            keep = record.group(1) in _WARNING_LEVELS
        elif line.startswith(("Traceback ", "[manual]", "[worker]")):
            keep = True
        if keep:
            kept.append(line)
    return "\n".join(kept)


def log_tail(text: str, size: int = MAX_LOG_CHARS) -> str:
    """The end of a log, from the beginning of a line on."""
    if len(text) <= size:
        return text
    tail = text[-size:]
    if text[-size - 1] == "\n":
        return tail
    _, newline, rest = tail.partition("\n")
    return rest if newline else tail


@require_GET
def api_app(request):
    """Public: whether this is a pipeline the app can talk to, and how. No user data."""
    return JsonResponse(
        {"api_version": APP_API_VERSION, "bearer": keycloak_configured(), "features": ["periods", "log"]}
    )


@require_GET
def api_periods(request):
    """The nights of one site, newest first, the latest attempt of each."""
    site = _find_site(request.GET.get("site", ""))
    if site is None:
        return JsonResponse({"error": "Unknown site"}, status=404)
    limit = _int_param(request, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _int_param(request, "offset", 0, 0)
    periods = latest_periods().filter(site=site).order_by("-date", "-id")
    return JsonResponse(
        {
            "site": _site_json(site),
            "count": periods.count(),
            "results": [_period_json(p) for p in periods.defer("logs")[offset : offset + limit]],
        }
    )


@require_GET
def api_period(request, pk: int):
    """One attempt: what needs a look in full, what went well as a number."""
    period = ReductionPeriod.objects.select_related("site").defer("logs").filter(pk=pk).first()
    if period is None:
        return JsonResponse({"error": "Unknown period"}, status=404)
    progress = period.progress or {}
    others = ReductionPeriod.objects.filter(site=period.site, date=period.date).exclude(pk=period.pk)
    return JsonResponse(
        {
            **_period_json(period),
            "site": period.site.siteid or period.site.name,
            "calibs": [
                {
                    key: calib.get(key)
                    for key in (
                        "image_type",
                        "instrument",
                        "binning",
                        "filter",
                        "exptime",
                        "filename",
                        "check",
                        "deviates",
                    )
                }
                for calib in progress.get("calibs", [])
            ],
            "rejected_frames": [
                {key: frame.get(key) for key in ("filename", "reason", "action")}
                for frame in progress.get("rejected", [])
            ],
            "failed_frames": [
                {"filename": item.get("filename"), "error": item.get("error")}
                for item in progress.get("frames", {}).get("items", [])
                if item.get("status") != "ok"
            ],
            "attempts": [
                {
                    "id": other.pk,
                    "status": other.status,
                    "started_at": _iso(other.started_at),
                    "finished_at": _iso(other.finished_at),
                }
                for other in others.defer("logs", "progress").order_by("-pk")
            ],
        }
    )


@require_GET
def api_period_log(request, pk: int):
    """The end of the log. `?level=warning`: only warnings and errors."""
    period = ReductionPeriod.objects.only("status", "logs").filter(pk=pk).first()
    if period is None:
        return JsonResponse({"error": "Unknown period"}, status=404)
    text = warning_lines(period.logs) if request.GET.get("level") == "warning" else period.logs
    tail = log_tail(text)
    return JsonResponse({"status": period.status, "log": tail, "size": len(text), "truncated": len(tail) < len(text)})
