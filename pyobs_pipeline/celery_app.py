import os
from typing import Any

from celery import Celery
from celery.signals import after_setup_logger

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
