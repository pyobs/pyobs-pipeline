import logging
import sys

from astropy import log as astropy_log
from astropy.logger import StreamHandler
from celery.signals import after_setup_logger
from celery.utils.log import LoggingProxy
from django.test import SimpleTestCase


class AstropyLoggingTests(SimpleTestCase):
    def setUp(self):
        handlers, stdout, stderr = astropy_log.handlers[:], sys.stdout, sys.stderr

        def restore():
            astropy_log.handlers[:] = handlers
            sys.stdout, sys.stderr = stdout, stderr

        self.addCleanup(restore)
        astropy_log.handlers[:] = [StreamHandler()]

    def _log_all_levels(self) -> list[tuple[str, str, str]]:
        """Log with astropy while stdout/stderr are redirected like in a Celery worker."""
        with self.assertLogs(level="INFO") as logs:
            sys.stdout = sys.stderr = LoggingProxy(logging.getLogger("celery.redirected"), logging.WARNING)
            astropy_log.info("splitting")
            astropy_log.warning("careful")
            astropy_log.error("broken")
        return [(r.levelname, r.name, r.getMessage()) for r in logs.records]

    def test_astropy_messages_logged_once_with_own_level(self):
        after_setup_logger.send(sender=None, logger=logging.getLogger())

        self.assertEqual(
            self._log_all_levels(),
            [("INFO", "astropy", "splitting"), ("WARNING", "astropy", "careful"), ("ERROR", "astropy", "broken")],
        )

    def test_duplicates_without_the_fix(self):
        """Guards the reason for the fix: without it, Celery logs astropy's output as warnings."""
        self.assertIn("celery.redirected", {name for _, name, _ in self._log_all_levels()})

    def test_other_handlers_are_kept(self):
        handler = logging.NullHandler()
        astropy_log.addHandler(handler)

        after_setup_logger.send(sender=None, logger=logging.getLogger())

        self.assertEqual(astropy_log.handlers, [handler])
