import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import logger


class DailyLoggerTests(unittest.TestCase):
    def test_structured_event_redacts_sensitive_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2026-12-03.log"
            with patch.object(logger, "_ACTIVE_LOG_FILE", str(path)):
                logger.log_event(
                    "TRIGU", "Запрос Bearer secret-value",
                    api_key="secret-key", supplies=3,
                )
            content = path.read_text(encoding="utf-8")
            self.assertIn(" | INFO | TRIGU | ", content)
            self.assertIn("supplies=3", content)
            self.assertIn("Bearer ***", content)
            self.assertNotIn("secret-value", content)
            self.assertNotIn("secret-key", content)

    def test_old_daily_logs_are_pruned_and_recent_logs_are_listed(self):
        with tempfile.TemporaryDirectory() as directory:
            old_path = Path(directory) / "2026-10-01.log"
            recent_path = Path(directory) / "2026-12-02.log"
            old_path.write_text("old", encoding="utf-8")
            recent_path.write_text("recent", encoding="utf-8")
            logger._cleanup_old_logs(
                directory, datetime.date(2026, 12, 3),
            )
            self.assertFalse(old_path.exists())
            with patch.object(logger, "get_log_dir", return_value=directory):
                self.assertEqual(
                    logger.list_log_files(),
                    [("2026-12-02", str(recent_path))],
                )
