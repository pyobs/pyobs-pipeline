Architecture
############

*pyobs-pipeline* is a stand-alone Django + Celery service — no fleet-module dependency, though
pipeline steps are typically ``pyobs.images.processors.*`` classes and I/O can point at a
`pyobs-archive <https://github.com/pyobs/pyobs-archive>`_ instance (below).

Domain model
************

- **Site** — an observing site (lat/lon/timezone) with a trigger rule for when its reduction
  period should run each day: ``sunrise``/``sunset`` + an hour offset, or a fixed local time.
- **Pipeline** — a named, reusable sequence of **PipelineStep** rows (an ordered dotted-path
  ``step_class``, e.g. ``pyobs.images.processors.misc.Calibration``, plus its JSON config), and
  top-level ``period_config`` (kwargs for the reduction object itself: ``min_flats``,
  ``filenames_calib``, ``create_calibs``, ``calib_science``).
- **SitePipeline** — assigns one Pipeline to one Site (one-to-one), with an input and output I/O
  config each: either a local directory (``{"path": "/data/raw"}``) or a pyobs-archive connection
  (``{"class": "pyobs.robotic.utils.archive.PyobsArchive", "url": "...", "token": "..."}``) — a
  site can read raw frames from one and write reduced frames to the other.
- **ReductionPeriod** — one day's reduction run for a site: ``PENDING`` (row created by the
  trigger event, not yet dispatched) → ``QUEUED`` → ``RUNNING`` → ``COMPLETED``/``FAILED``, or
  ``CANCELLED`` (manually stopped or reset). Carries ``logs`` (plain text, polled live — see
  below) and ``progress`` (JSON: per-calib and per-frame status).

Scheduling and execution
***************************

Celery Beat, using the DB-backed ``reduction.scheduler.DbScheduler`` (not the static
crontab-in-settings scheduler Celery ships with), evaluates each enabled Site's trigger rule and
creates a ``PENDING`` ``ReductionPeriod`` when it fires. The Celery **worker** then picks it up
and runs the assigned Pipeline's steps in order against the input I/O, writing to the output I/O.

Stopping a running period (``period_stop``) calls ``revoke(terminate=True)`` on its Celery task —
this only actually kills the process because the worker service runs with ``--pool=prefork``
(see :doc:`installation`); other pool types can't terminate a running task, only mark it revoked.

The JSON endpoint ``/periods/<pk>/api/status/`` is polled by the period detail page's log
viewer while a period is ``QUEUED``/``RUNNING`` — logs live only in the DB
(``ReductionPeriod.logs``), there's no file to tail. It returns ``status``, ``status_display``,
``logs``, ``progress``, ``started_at``, ``finished_at``.

API for the app
***************

``reduction/api.py`` has a read-only JSON API for the pyobs app (pyobs-web-client). It takes a Keycloak
access token in ``Authorization: Bearer`` (audience: this service's client id, same group as for the
web login) or an existing login. Without either it answers 401.

- ``GET /api/app/`` — public: API version, whether token login is configured, features.
- ``GET /api/periods/?site=<siteid>`` — the site with its next run, and the latest attempt of each
  night with counts, newest first. ``limit`` (default 30, at most 100) and ``offset``.
- ``GET /api/periods/<pk>/`` — one attempt: masters, rejected raw frames, failed science frames, and
  the other attempts of that night.
- ``GET /api/periods/<pk>/log/`` — the last 200,000 characters of the log, ``?level=warning`` for
  warnings and errors only.

A token opens only the endpoints in ``reduction.middleware.BEARER_ALLOWED_URL_NAMES``. No answer
holds a site's input/output config (it can contain archive tokens), a pipeline's config or a task id.
