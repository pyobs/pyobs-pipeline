import logging
import os
from typing import Any

from celery import Celery
from celery.signals import after_setup_logger, worker_init

log = logging.getLogger(__name__)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pyobs_pipeline.settings")

app = Celery("pyobs_pipeline")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@after_setup_logger.connect
def remove_astropy_console_handler(**kwargs: Any) -> None:
    """Astropy's logger prints to stdout/stderr and also propagates to the root logger. Celery logs everything
    printed as a warning, so each message would show up twice, even an INFO as a warning."""
    from astropy import log
    from astropy.logger import StreamHandler

    for handler in log.handlers[:]:
        if isinstance(handler, StreamHandler):
            log.removeHandler(handler)


@worker_init.connect
def fail_orphaned_runs(**kwargs: Any) -> None:
    """Runs that were killed with the last worker, before it accepts new ones. When a container is stopped, Celery
    waits for the running tasks without telling them, until Docker kills everything, so they can't do it themselves."""
    from django.db import connection

    from reduction.period_actions import fail_orphaned_periods

    count = fail_orphaned_periods()
    if count:
        log.warning("%d runs were killed with the last worker, marked as failed.", count)
    connection.close()  # the worker processes are forked from this one
