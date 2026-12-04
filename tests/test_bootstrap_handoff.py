"""Regression: Windows launcher must preserve argv and wait for child status."""
from pathlib import Path
import importlib.util
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("owner_bootstrap", ROOT / "scripts/bootstrap.py")
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)

class BootstrapHandoffTests(unittest.TestCase):
    def test_windows_wait_and_argument_integrity(self):
        exe = ROOT / "owner path with spaces" / "python.exe"
        argv = [str(exe), "-m", "ecosound", "serve", "--archive",
                str(ROOT / "archive with spaces"), "--port", "0"]
        with patch.object(bootstrap.sys, "platform", "win32"), \
             patch.object(bootstrap.subprocess, "run", return_value=subprocess.CompletedProcess(argv, 2)) as run, \
             patch.object(bootstrap.os, "execve") as execve:
            self.assertEqual(bootstrap.launch_server(exe, argv), 2)
            run.assert_called_once_with(argv, cwd=ROOT, env=bootstrap.clean_env())
            execve.assert_not_called()

    def test_posix_exec_handoff_preserved(self):
        exe = ROOT / ".venv/bin/python"
        argv = [str(exe), "-m", "ecosound", "serve"]
        with patch.object(bootstrap.sys, "platform", "linux"), \
             patch.object(bootstrap.os, "execve", side_effect=OSError("exec witness")) as execve, \
             patch.object(bootstrap.subprocess, "run") as run:
            with self.assertRaisesRegex(OSError, "exec witness"):
                bootstrap.launch_server(exe, argv)
            execve.assert_called_once_with(str(exe), argv, bootstrap.clean_env())
            run.assert_not_called()
