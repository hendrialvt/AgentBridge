"""Offline check of the profile permissions and console used for isolated sign-in."""

from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from isolation_auth import auth_profile, provider_home, run_isolated
from isolation_probe import Windows, icacls, isolated_environment, stage_runtime


@unittest.skipUnless(os.name == "nt", "requires Windows AppContainer profiles")
class AuthIsolationTests(unittest.TestCase):
    def test_console_profile_persistence_and_cross_profile_denial(self):
        windows = Windows()
        auth = f"AgentBridge.AuthTest.{uuid4().hex}"
        other = f"AgentBridge.AuthTest.{uuid4().hex}"
        self.addCleanup(windows.DeleteAppContainerProfile, auth)
        self.addCleanup(windows.DeleteAppContainerProfile, other)
        root = Path(self.enterContext(TemporaryDirectory(prefix="AgentBridgeAuthTest-")))
        python, _ = stage_runtime(root)
        with auth_profile(windows, auth) as (sid, package, profile_path):
            home = provider_home(profile_path)
            icacls(root, "/grant", f"*{package}:(RX)")
            icacls(python.parent, "/grant", f"*{package}:(OI)(CI)(RX)")
            # Use a real interactive child console, with harmless input and no provider.
            create = ("import sys; from pathlib import Path; "
                      "assert sys.stdin.isatty() and sys.stdout.isatty(); "
                      "Path('fixture').write_text('persisted')")
            command = [str(python), "-B", "-c", create]
            self.assertEqual(run_isolated(windows, command, home, isolated_environment(home, home),
                                          sid, console=True), 0)
        with auth_profile(windows, auth) as (sid, reopened_package, reopened_path):
            self.assertEqual((reopened_package, reopened_path), (package, profile_path))
            command = [str(python), "-B", "-c",
                       "from pathlib import Path; assert Path('fixture').read_text() == 'persisted'"]
            self.assertEqual(run_isolated(windows, command, home, isolated_environment(home, home), sid), 0)
        with auth_profile(windows, other) as (sid, other_package, other_path):
            other_home = provider_home(other_path)
            icacls(root, "/grant", f"*{other_package}:(RX)")
            icacls(python.parent, "/grant", f"*{other_package}:(OI)(CI)(RX)")
            denied = ("import sys\nfrom pathlib import Path\n"
                      "fixture = Path(sys.argv[1])\n"
                      "for operation in (fixture.read_bytes, lambda: fixture.write_bytes(b'changed')):\n"
                      "    try:\n"
                      "        operation()\n"
                      "    except PermissionError:\n"
                      "        continue\n"
                      "    raise AssertionError('Profile data was accessible')\n")
            command = [str(python), "-B", "-c", denied, str(home / "fixture")]
            self.assertEqual(run_isolated(windows, command, other_home,
                                          isolated_environment(other_home, other_home), sid), 0)
        self.assertEqual((home / "fixture").read_text(), "persisted")
