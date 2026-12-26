import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import start
from scripts import runtime


class InstallerTests(unittest.TestCase):
    def test_all_native_targets_have_a_pinned_archive(self):
        for system in ("linux", "darwin", "win32"):
            for arch, cpu in (
                ("x86_64", "x64"),
                ("AMD64", "x64"),
                ("aarch64", "arm64"),
                ("arm64", "arm64"),
            ):
                name = runtime.target(system, arch)
                self.assertEqual(name, system + "-" + cpu)
                self.assertRegex(runtime.DIGESTS[name], "^[0-9a-f]{64}$")
        for system, cpu in (("win32", "x86"), ("linux", "armv7"), ("unknown", "arm64")):
            with self.assertRaises(SystemExit):
                runtime.target(system, cpu)

    def test_venv_executables(self):
        self.assertEqual(
            start.python_path(Path("app"), "win32"), Path("app/.venv/Scripts/python.exe")
        )
        for system in ("linux", "darwin"):
            self.assertEqual(start.python_path(Path("app"), system), Path("app/.venv/bin/python"))

    def test_reject_corrupt_archive_before_extracting_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.zip"
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(SystemExit, "контрольная сумма"):
                runtime.unpack(path, Path(tmp) / "test", "linux-x64")
            self.assertFalse((Path(tmp) / "test").exists())

    def test_offline_install_and_second_launch_use_cache(self):
        with tempfile.TemporaryDirectory(prefix="Office DJ ") as directory:
            root = Path(directory)
            vendor = root / "vendor"
            vendor.mkdir()
            for platform in ("win32", "linux"):
                name = platform + "-x64"
                path = vendor / f"electron-v{runtime.VERSION}-{name}.zip"
                with zipfile.ZipFile(path, "w") as archive:
                    info = zipfile.ZipInfo(runtime.EXECUTABLES[platform])
                    info.external_attr = 0o755 << 16
                    archive.writestr(info, "fixture")
                with (
                    patch.dict(os.environ, DJ_ELECTRON=""),
                    patch.object(sys, "platform", platform),
                    patch.object(runtime, "native_target", return_value=name),
                    patch.object(runtime, "cache_dir", return_value=root / "cache"),
                    patch.dict(
                        runtime.DIGESTS, {name: hashlib.sha256(path.read_bytes()).hexdigest()}
                    ),
                    patch("urllib.request.urlopen", side_effect=AssertionError("network")),
                ):
                    if platform == "win32" and os.name != "nt":
                        # Windows runs .exe files without a POSIX permission bit.
                        with patch.object(os, "access", return_value=True):
                            installed = runtime.install_electron(root)
                    else:
                        installed = runtime.install_electron(root)
                    path.unlink()
                    self.assertEqual(installed, runtime.install_electron(root))
                    self.assertEqual(installed.read_bytes(), b"fixture")

    def test_optional_sdk_rejects_an_unrecognised_archive(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(start, "INTEGRATION", Path(tmp)):
            start.install_messenger()
            (Path(tmp) / start.SDK_NAME).write_bytes(b"unexpected")
            (Path(tmp) / "pnpm-lock.yaml").write_text("empty")
            with self.assertRaises(ValueError):
                start.install_messenger()
            self.assertFalse((Path(tmp) / "node_modules").exists())
