import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMessageBox

import core.app_update as update_module
from core.app_update import (
    ReleaseInfo, UpdateError, download_release_installer, fetch_latest_release,
    is_update_available, parse_installed_version, parse_release_version,
    start_installer_after_exit,
)


class FakeResponse:
    def __init__(self, data, headers=None):
        self._stream = io.BytesIO(data)
        self.headers = headers or {}

    def read(self, size=-1):
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _release_payload(version="v1.2.3", content=b"installer"):
    digest = hashlib.sha256(content).hexdigest()
    return {
        "tag_name": version,
        "html_url": f"https://github.com/chepuhachepuha/RexArticle/releases/tag/{version}",
        "assets": [{
            "name": f"RexArticles-Setup-{version}.exe",
            "browser_download_url": "https://github.com/example/installer.exe",
            "digest": f"sha256:{digest}",
        }],
    }


class AppUpdateTests(unittest.TestCase):
    def test_versions_are_strict_and_comparable(self):
        self.assertEqual(parse_release_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_installed_version("1.2.3"), (1, 2, 3))
        self.assertIsNone(parse_release_version("v1.2"))
        self.assertIsNone(parse_installed_version("0.0.0-dev"))
        release = ReleaseInfo(
            "1.2.4", (1, 2, 4), "https://example.test/release",
            "https://example.test/installer.exe", "0" * 64,
        )
        self.assertTrue(is_update_available("1.2.3", release))
        self.assertFalse(is_update_available("1.2.4", release))

    def test_fetches_matching_installer_from_latest_release(self):
        payload = _release_payload()
        opener = Mock(return_value=FakeResponse(json.dumps(payload).encode("utf-8")))
        release = fetch_latest_release(opener=opener)
        self.assertEqual(release.version, "1.2.3")
        self.assertEqual(release.installer_url, "https://github.com/example/installer.exe")
        self.assertEqual(release.sha256, hashlib.sha256(b"installer").hexdigest())
        self.assertEqual(opener.call_args.args[0].full_url, update_module.GITHUB_LATEST_RELEASE_URL)

    def test_rejects_release_without_matching_verified_asset(self):
        payload = _release_payload()
        payload["assets"][0]["name"] = "other.exe"
        with self.assertRaisesRegex(UpdateError, "нет установщика"):
            fetch_latest_release(
                opener=Mock(return_value=FakeResponse(json.dumps(payload).encode("utf-8")))
            )

    def test_download_verifies_checksum_and_cleans_failed_temporary_file(self):
        content = b"verified-installer"
        digest = hashlib.sha256(content).hexdigest()
        release = ReleaseInfo(
            "1.2.3", (1, 2, 3), "https://example.test/release",
            "https://example.test/installer.exe", digest,
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = download_release_installer(
                release,
                directory,
                opener=Mock(return_value=FakeResponse(
                    content, {"Content-Length": str(len(content))}
                )),
            )
            self.assertEqual(Path(destination).read_bytes(), content)

            invalid = ReleaseInfo(
                "1.2.4", (1, 2, 4), "https://example.test/release",
                "https://example.test/installer.exe", "0" * 64,
            )
            with self.assertRaisesRegex(UpdateError, "Контрольная сумма"):
                download_release_installer(
                    invalid,
                    directory,
                    opener=Mock(return_value=FakeResponse(content)),
                )
            self.assertFalse(
                os.path.exists(os.path.join(directory, "RexArticles-Setup-v1.2.4.exe.part"))
            )

    def test_windows_updater_waits_for_parent_then_restarts_app(self):
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / "update.exe"
            application = Path(directory) / "RexArticles.exe"
            installer.touch()
            application.touch()
            popen = Mock()
            with patch.object(update_module.sys, "platform", "win32"):
                start_installer_after_exit(
                    str(installer), str(application), parent_pid=4321, popen=popen,
                )
            command = popen.call_args.args[0]
            self.assertEqual(command[:4], ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy"])
            self.assertIn("Get-Process -Id 4321", command[-1])
            self.assertIn("/SILENT", command[-1])
            self.assertIn(str(application), command[-1])


class SettingsUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _open_settings(self, directory):
        import gui.settings_window as settings_module

        patches = (
            patch.object(settings_module, "load_stores", return_value={}),
            patch.object(
                settings_module,
                "get_data_path",
                side_effect=lambda name: str(Path(directory) / name),
            ),
            patch.object(settings_module, "load_api_key", return_value=""),
            patch.object(
                settings_module,
                "load_product_image_preferences",
                return_value=(False, set()),
            ),
        )
        for active_patch in patches:
            active_patch.start()
            self.addCleanup(active_patch.stop)
        return settings_module, settings_module.SettingsWindow()

    def test_personalization_includes_manual_update_button(self):
        with tempfile.TemporaryDirectory() as directory:
            _, window = self._open_settings(directory)
            try:
                self.assertEqual(window.update_check_button.text(), "Проверить обновления")
                self.assertIn("Текущая версия", window.update_version_label.text())
            finally:
                window.close()

    def test_non_windows_click_does_not_make_network_request(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_module, window = self._open_settings(directory)
            try:
                with patch.object(settings_module.sys, "platform", "darwin"), patch.object(
                    settings_module.QMessageBox, "information"
                ) as information, patch.object(
                    settings_module, "fetch_latest_release"
                ) as fetch:
                    window._check_for_updates()
                information.assert_called_once()
                fetch.assert_not_called()
            finally:
                window.close()
