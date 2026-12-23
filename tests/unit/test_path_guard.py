import os
import tempfile
import unittest
from pathlib import Path

from src.utils.path_guard import (
    PathSecurityError,
    is_sensitive_path,
    normalize_relative_path,
    resolve_within,
    safe_lexical_join,
)


class TestPathNormalization(unittest.TestCase):

    def test_normalizes_windows_separators(self):
        self.assertEqual(
            normalize_relative_path(r".\src\app.py"),
            "src/app.py",
        )

    def test_rejects_empty_path(self):
        with self.assertRaises(PathSecurityError):
            normalize_relative_path("   ")

    def test_rejects_absolute_paths(self):
        with self.assertRaises(PathSecurityError):
            normalize_relative_path("/etc/passwd")

        with self.assertRaises(PathSecurityError):
            normalize_relative_path(r"C:\Users\test\file.txt")

    def test_rejects_traversal(self):
        with self.assertRaises(PathSecurityError):
            normalize_relative_path("../outside.txt")

        with self.assertRaises(PathSecurityError):
            normalize_relative_path("src/../../outside.txt")


class TestSensitivePaths(unittest.TestCase):

    def test_blocks_environment_and_credential_paths(self):
        for path in (
            ".env",
            ".env.local",
            "secrets/token.txt",
            "credentials/db.json",
            "certs/server.pem",
            "private.key",
            ".git/config",
            ".omega/chat-memory.json.key",
        ):
            with self.subTest(path=path):
                self.assertTrue(is_sensitive_path(path))

    def test_allows_normal_source_paths(self):
        self.assertFalse(is_sensitive_path("project/src/app.py"))
        self.assertFalse(is_sensitive_path("README.md"))


class TestResolveWithin(unittest.TestCase):

    def test_resolves_path_inside_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "src" / "app.py"
            target.parent.mkdir()
            target.write_text("print('ok')\n", encoding="utf-8")

            resolved = resolve_within(root, "src/app.py")

            self.assertEqual(resolved, target.resolve())

    def test_rejects_escape_outside_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            root.mkdir()

            with self.assertRaises(PathSecurityError):
                resolve_within(root, "../outside.txt")

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "repo"
            outside = base / "outside.txt"
            root.mkdir()
            outside.write_text("secret", encoding="utf-8")

            link = root / "link.txt"

            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are not available on this host.")

            with self.assertRaises(PathSecurityError):
                resolve_within(root, "link.txt")

    def test_safe_lexical_join_rejects_parent_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            # safe_lexical_join returns a resolved path; compare against
            # the resolved root so Windows short names and macOS /var
            # symlinks do not cause false failures.
            root = Path(directory).resolve()
            joined = safe_lexical_join(root, "src/app.py")
            self.assertEqual(joined, root / "src" / "app.py")

            with self.assertRaises(PathSecurityError):
                safe_lexical_join(root, "../app.py")


if __name__ == "__main__":
    unittest.main()
