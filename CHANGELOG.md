# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Entries for releases before this file existed were generated from commit subjects.

## [Unreleased]

## [2.6.0] - 2026-12-31

- Fix open redirect: `next` is only followed after login if it stays on the same host. Before, a prepared link could send users to another site.
- Where Keycloak is configured, local passwords are refused. If Keycloak is down, `manage.py emergency_link` prints a one-time login link. `PASSWORD_LOGIN=1` keeps the passwords. Everyone has to log in once more after the update. Needs pyobs-auth 2.4.0.

## [2.5.5] - 2026-12-28

- Fix runs staying "running" forever after the worker was killed, e.g. by an update: they are marked as failed when the worker starts. They have to be restarted by hand.
- Add `manage.py check_idle`, which exits with code 75 while a reduction is running, as a pre-update command for Watchtower.
- Require pyobs-core 2.58.2, which clips outliers when raw frames are combined into a master bias, dark or flat. Before, a single bad frame shifted the whole master.

## [2.5.4] - 2026-12-27

- Fix Beat stopping or hanging when the IERS server is down or slow: the turnover times now always use the table bundled with astropy-iers-data. Updated that table to 2026-12-21.

## [2.5.3] - 2026-12-27

- Require pyobs-core 2.56.2, which fixes wrong uncertainties for integer raw frames without a master bias, if `DET-GAIN` is an integer.

## [2.5.2] - 2026-12-27

- Fix astropy and ccdproc messages showing up twice in the log of a run, the second time as a `celery.redirected` warning whatever their level was.
- Require pyobs-core 2.56.1. **Uncertainties (`UNCERT`) and flux errors (`fluxerr*`) of newly reduced frames get smaller**, they were too large before. Frames that are already reduced keep the old values. The warning about negative values, logged for every science frame, is gone.

## [2.5.1] - 2026-12-27

- Fix stopped runs going back to "running": the terminated task wrote its old status over the "cancelled" set by Stop. A run terminated for another reason is now marked as failed.

## [2.5.0] - 2026-12-27

- Add a read-only JSON API for the pyobs app (`/api/app/`, `/api/periods/`), with a Keycloak access token or a login. Requests to `/api/` without a login get a 401 instead of the login page.

## [2.4.0] - 2026-12-27

- Show how master calibration frames compare with those of other nights on the period page, and highlight deviating ones. Off until `level_history_limits` or `flat_history_limits` is set in a pipeline's period config. Requires pyobs-core 2.56.0.

## [2.3.0] - 2026-12-26

- Show raw calibration frames rejected by the reduction's level checks on the period page. Requires pyobs-core 2.55.0, which by default marks bad raw bias and dark frames invalid in the archive.

## [2.2.2] - 2026-10-04

- Add MIT LICENSE
- docs: mark Keycloak login plan implemented/deployed, close #17

## [2.2.1] - 2026-09-13

- fix: sidebar username comment leaking into rendered output

## [2.2.0] - 2026-09-13

- feat: add Keycloak/OIDC login via pyobs-auth

## [2.1.1] - 2026-09-09

- feat: mark a period COMPLETED_WITH_ERRORS when Reduction reports frame/calib failures
- docs: fix stale pyobs-core dependency description in CLAUDE.md
- Address review nits: doc drift + rounding disagreement
- Support per-exptime dark masters: config + exptime in period UI
- Require stable pyobs-core>=2.0.0
- Remove cross-repo specs/ link from README
- Add UI screenshots to docs and README
- Add Dependabot auto-merge workflow for patch/minor updates
- Add .readthedocs.yml

## [2.1.0] - 2026-09-01

- docs: fix stale pyobs-core dependency description in CLAUDE.md
- Address review nits: doc drift + rounding disagreement
- Support per-exptime dark masters: config + exptime in period UI

## [2.0.0] - 2026-08-26

- Require stable pyobs-core>=2.0.0
- Remove cross-repo specs/ link from README
- Add UI screenshots to docs and README
- Add Dependabot auto-merge workflow for patch/minor updates
- Add .readthedocs.yml
- Add Sphinx docs from scratch
- Fix login 403 behind TLS-terminating proxy: support CSRF_TRUSTED_ORIGINS
- CI: run collectstatic before tests
- Fix ADMIN_PASSWORD_HASH escaping docs and guard against regression (#4)
- Add a distinct favicon and login icon
- Add configurable pyobs logo to sidebar header
- Add light/dark mode switcher and version display
- to 2.0.0.dev

## [0.3.0] - 2026-08-11

- Add whitenoise for static file serving in production
- Change pyobs-core pin from exact to lower bound

## [0.2.0] - 2026-08-10

- Add CI workflows: run tests, publish Docker image to GHCR on release
- Drop per-frame list from progress card, move progress bar below calibs
- Add live progress reporting to the reduction detail page, pin pyobs-core release
- Collapse dashboard recent periods and site cards to latest per site/date
- Collapse reduction periods list to latest per site/date, add history view
- Add Site.siteid, reject slashes in Site.name, flush logs live during a run
- Add CLAUDE.md
- Surface on_error for every step, move it + Save into the card header
- Hide the archive field in the pipeline step editor
- Pick up pyobs-core's archive-propagation fix, add regression test
- Discover all image processors dynamically instead of a curated list
- Replace SitePipeline I/O JSON textareas with structured form fields
- Add tests (Step 10)
- Add Dockerfile, Compose, and deploy docs (Step 9)
- Add dashboard (Step 8)
- Add log viewer auto-refresh (Step 7)
- Add ReductionPeriod management views (Step 6)
- Add Celery + Redis integration (Step 5)
- Add pipeline builder views (Step 4)
- Add site management views (Step 3)
- Scaffold Django project and reduction models
