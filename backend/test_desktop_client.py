import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.desktop_client import DesktopClient


class DesktopClientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.exe = Path(temp.name, "runfold-runo.exe")
        self.exe.touch()
        self.client = DesktopClient(25541, self.exe)
        self.health = {"engine": "Runfold", "port": 25541, "runo_protocol": 1}
        env = patch.dict(os.environ, RUNFOLD_RUNO_LOCAL="0", AUTOFORGE_PORT="18765")
        browser = patch("app.desktop_client.webbrowser.open")
        spawn = patch("app.desktop_client.subprocess.Popen")
        for mock in (env, browser, spawn):
            self.addCleanup(mock.stop)
        env.start()
        self.browse = browser.start()
        self.spawn = spawn.start()

    def test_rejects_wrong_service_port_and_profile(self):
        for change in ({"engine": "Other"}, {"port": 18765}, {"runo_local": True}):
            self.client.open({**self.health, **change})
        self.client.open({})
        self.spawn.assert_not_called()
        self.browse.assert_not_called()

    def test_studio_and_older_server_use_workbench(self):
        self.client.open(self.health)
        self.browse.assert_called_once_with("http://127.0.0.1:25541/")
        self.browse.reset_mock()
        self.client.open({**self.health, "runo_protocol": 0}, studio=False)
        self.browse.assert_called_once_with("http://127.0.0.1:25541/")
        self.spawn.assert_not_called()

    def test_runs_once_with_correct_port_and_stops_only_its_own_window(self):
        process = self.spawn.return_value
        process.wait.side_effect = subprocess.TimeoutExpired(str(self.exe), 22)
        process.poll.return_value = None
        self.client.open(self.health, studio=False)
        self.client.open(self.health, studio=False)
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0], [str(self.exe)])
        self.assertEqual(self.spawn.call_args.kwargs["env"]["AUTOFORGE_PORT"], "25541")
        self.assertEqual(os.environ["AUTOFORGE_PORT"], "18765")
        with patch("app.desktop_client._request_close") as close:
            self.client.close()
            close.assert_called_once_with(process.pid)
        self.client.open(self.health, studio=False)
        self.spawn.assert_called_once()
        self.browse.assert_not_called()

    def test_normal_close_or_already_running_never_opens_browser(self):
        self.spawn.return_value.wait.side_effect = [0, 6]
        self.client.open(self.health, studio=False)
        self.client.open(self.health, studio=False)
        self.assertEqual(self.spawn.call_count, 2)
        self.browse.assert_not_called()

    def test_startup_failure_and_missing_shell_use_browser_assistant(self):
        self.spawn.return_value.wait.return_value = 3
        self.spawn.return_value.returncode = 3
        self.client.open(self.health, studio=False)
        self.spawn.side_effect = OSError("WebView unavailable")
        self.client.open(self.health, studio=False)
        self.exe.unlink()
        self.client.open(self.health, studio=False)
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual([args[0][0] for args in self.browse.call_args_list],
                         ["http://127.0.0.1:25541/?runo=1"] * 3)

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_service_tray_menu(self):
        import desktop_entry as entry
        with patch.object(entry, "IS_FROZEN", False):
            items = dict(entry._menu_items(False, False))
            self.assertNotIn(entry.ID_RELAUNCH_ADMIN, items)
            self.assertNotIn(entry.ID_CHECK_UPDATE, items)
            self.assertNotIn(entry.ID_OPEN_SPOTLIGHT, items)
            self.assertNotIn("Alt+Space", items[entry.ID_OPEN_RUNO])
            self.assertIn(entry.ID_STOP_ALL, items)
            self.assertIn(entry.ID_EXIT, items)
        with patch.object(entry, "IS_FROZEN", True), patch.object(entry, "is_running_as_admin", return_value=False):
            items = dict(entry._menu_items(True, True))
            self.assertIn(entry.ID_RELAUNCH_ADMIN, items)
            self.assertIn(entry.ID_CHECK_UPDATE, items)
            self.assertIn("Alt+Space", items[entry.ID_OPEN_RUNO])

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_launcher_routes_to_tray_and_only_stops_its_own_process(self):
        import desktop_entry as entry

        def identify(hwnd, pid):
            pid._obj.value = 456

        with patch.object(entry, "user32") as api, patch.object(entry.httpx, "Client") as http:
            api.FindWindowW.return_value = 123
            api.GetWindowThreadProcessId.side_effect = identify
            with patch.object(sys, "argv", ["desktop_entry.py", "--stop-owner", "789"]):
                with self.assertRaises(SystemExit):
                    entry.main()
                api.PostMessageW.assert_not_called()
            with patch.object(sys, "argv", ["desktop_entry.py", "--show-orb"]):
                entry.main()
                api.PostMessageW.assert_called_once_with(123, entry.WM_COMMAND, entry.ID_OPEN_RUNO, 0)
            api.PostMessageW.reset_mock()
            with patch.object(sys, "argv", ["desktop_entry.py", "--stop-owner", "789", "456"]):
                entry.main()
                api.PostMessageW.assert_called_once_with(123, entry.WM_COMMAND, entry.ID_EXIT, 0)
            http.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_service_tray_restores_icon_opens_web_by_default_and_exits(self):
        import desktop_entry as entry
        import threading
        import uuid

        added = threading.Event()
        exited = threading.Event()
        calls = []

        def notify(action, data):
            calls.append(action)
            if action == entry.NIM_ADD:
                added.set()
            return True

        identity = ("RunfoldTest" + uuid.uuid4().hex, "test")
        with patch.object(entry, "_window_identity", return_value=identity), \
                patch.object(entry, "_desktop_client", return_value=self.client), \
                patch.object(entry, "_open_client") as open_client, \
                patch.object(entry.shell32, "Shell_NotifyIconW", notify), \
                patch.object(entry.user32, "RegisterHotKey", return_value=False), \
                patch.object(entry, "_load_tray_icon", return_value=0):
            close = entry.start_service_tray(exited.set)
            try:
                self.assertTrue(added.wait(3))
                hwnd = entry.user32.FindWindowW(*identity)
                self.assertTrue(hwnd)
                added.clear()
                entry.user32.PostMessageW(hwnd, entry.user32.RegisterWindowMessageW("TaskbarCreated"), 0, 0)
                self.assertTrue(added.wait(3))
                entry.user32.PostMessageW(hwnd, entry.WM_TRAYICON, 1, entry.WM_LBUTTONDBLCLK)
                entry.user32.PostMessageW(hwnd, entry.WM_COMMAND, entry.ID_OPEN_RUNO, 0)
                entry.user32.PostMessageW(hwnd, entry.WM_COMMAND, entry.ID_EXIT, 0)
                self.assertTrue(exited.wait(3))
                self.browse.assert_called_once_with(self.client.url)
                open_client.assert_called_once_with(self.client, use_studio=False)
            finally:
                close()
            self.assertEqual(calls, [entry.NIM_ADD, entry.NIM_ADD, entry.NIM_DELETE])
            self.assertFalse(entry.user32.FindWindowW(*identity))

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_second_launch_uses_the_existing_tray_and_respects_silent_boot(self):
        with patch.dict(os.environ, AUTOFORGE_DATA_DIR=str(self.exe.parent)):
            import desktop_entry as entry
        with patch.object(entry, "user32") as api, patch.object(entry.httpx, "Client") as http:
            api.FindWindowW.return_value = 123
            for args, cmd in (([], entry.ID_OPEN_STUDIO), (["--studio"], entry.ID_OPEN_STUDIO),
                              (["--desktop"], entry.ID_OPEN_RUNO), (["--desktop", "--no-browser"], None),
                              (["--no-browser"], None), (["--no-browser", "--studio"], None)):
                with self.subTest(argv=args), patch.object(sys, "argv", ["Runfold", *args]):
                    api.PostMessageW.reset_mock()
                    entry.main()
                    if cmd is None:
                        api.PostMessageW.assert_not_called()
                    else:
                        api.PostMessageW.assert_called_once_with(123, entry.WM_COMMAND, cmd, 0)
            http.assert_not_called()
            self.spawn.assert_not_called()
            self.browse.assert_not_called()
