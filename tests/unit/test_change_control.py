import subprocess
import tempfile
import unittest
from pathlib import Path

from src.remediation.change_control import (
    BackupManager,
    ChangeControlError,
    ChangePolicy,
    ChangeSet,
    GitInspector,
    RepositorySnapshot,
    build_diff,
)


def write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class TestRepositorySnapshot(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_directory.name) / "repo"
        self.repo.mkdir()

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_detects_modified_added_and_deleted_files(self):
        write_file(self.repo / "modify.py", "old\n")
        write_file(self.repo / "delete.py", "delete\n")
        write_file(self.repo / "keep.py", "keep\n")
        before = RepositorySnapshot.capture(self.repo)

        write_file(self.repo / "modify.py", "new\n")
        write_file(self.repo / "added.py", "added\n")
        (self.repo / "delete.py").unlink()
        after = RepositorySnapshot.capture(self.repo)

        changes = before.compare(after)

        self.assertEqual(changes.modified, ("modify.py",))
        self.assertEqual(changes.added, ("added.py",))
        self.assertEqual(changes.deleted, ("delete.py",))
        self.assertEqual(
            changes.changed_files,
            ["added.py", "delete.py", "modify.py"],
        )

    def test_excludes_runtime_and_vcs_directories(self):
        write_file(self.repo / ".git" / "config", "secret\n")
        write_file(
            self.repo / ".scannerwork" / "report-task.txt",
            "metadata\n",
        )
        write_file(self.repo / "node_modules" / "pkg" / "index.js", "x\n")
        write_file(self.repo / "__pycache__" / "app.pyc", "x\n")
        write_file(self.repo / "app.py", "print('ok')\n")

        snapshot = RepositorySnapshot.capture(self.repo)

        self.assertEqual(list(snapshot.files), ["app.py"])


class TestBackupManager(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.backup_root = self.base / "backups"
        write_file(self.repo / "app.py", "original\n")
        write_file(self.repo / "deleted.py", "keep me\n")

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_backup_and_restore_round_trip(self):
        manager = BackupManager(self.backup_root)
        before = RepositorySnapshot.capture(self.repo)
        backup_repo = manager.create_backup(self.repo)

        write_file(self.repo / "app.py", "changed\n")
        write_file(self.repo / "added.py", "new\n")
        (self.repo / "deleted.py").unlink()
        after = RepositorySnapshot.capture(self.repo)
        changes = before.compare(after)

        result = manager.restore(
            self.repo,
            backup_repo,
            before,
            after,
            changes,
        )

        self.assertTrue(result.restored)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "original\n",
        )
        self.assertTrue((self.repo / "deleted.py").is_file())
        self.assertFalse((self.repo / "added.py").exists())
        self.assertEqual(
            RepositorySnapshot.capture(self.repo).files,
            before.files,
        )

    def test_restore_refuses_to_overwrite_concurrent_changes(self):
        manager = BackupManager(self.backup_root)
        before = RepositorySnapshot.capture(self.repo)
        backup_repo = manager.create_backup(self.repo)

        write_file(self.repo / "app.py", "attempt\n")
        after = RepositorySnapshot.capture(self.repo)
        changes = before.compare(after)
        write_file(self.repo / "app.py", "concurrent\n")

        result = manager.restore(
            self.repo,
            backup_repo,
            before,
            after,
            changes,
        )

        self.assertFalse(result.restored)
        self.assertIn("concurrent", result.reason)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "concurrent\n",
        )

    def test_backup_root_inside_repository_is_rejected(self):
        manager = BackupManager(self.repo / "backups")

        with self.assertRaises(ChangeControlError):
            manager.create_backup(self.repo)


class TestDiffAndPolicy(unittest.TestCase):

    def test_build_diff_counts_changed_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repo = base / "repo"
            repo.mkdir()
            write_file(repo / "app.py", "a\nb\n")
            before = RepositorySnapshot.capture(repo)
            backup = BackupManager(base / "backups").create_backup(repo)

            write_file(repo / "app.py", "a\nc\n")
            after = RepositorySnapshot.capture(repo)
            changes = before.compare(after)

            diff = build_diff(repo, backup, changes)

        self.assertEqual(diff.changed_line_count, 2)
        self.assertIn("-b", diff.text)
        self.assertIn("+c", diff.text)
        self.assertFalse(diff.truncated)

    def test_policy_accepts_allowed_change(self):
        policy = ChangePolicy.create(
            {"app.py"},
            max_files=1,
            max_diff_lines=5,
        )
        changes = ChangeSet(
            modified=("app.py",),
            added=(),
            deleted=(),
        )

        decision = policy.validate(changes, 2)

        self.assertTrue(decision.ok)
        self.assertIsNone(decision.reason)

    def test_policy_rejects_no_changes(self):
        policy = ChangePolicy.create({"app.py"})

        decision = policy.validate(ChangeSet((), (), ()), 0)

        self.assertFalse(decision.ok)
        self.assertIn("No changes", decision.reason)

    def test_policy_rejects_too_many_files(self):
        policy = ChangePolicy.create(
            {"app.py", "other.py"},
            max_files=1,
        )
        changes = ChangeSet(
            modified=("app.py", "other.py"),
            added=(),
            deleted=(),
        )

        decision = policy.validate(changes, 2)

        self.assertFalse(decision.ok)
        self.assertIn("Too many files", decision.reason)

    def test_policy_rejects_unrelated_files(self):
        policy = ChangePolicy.create({"app.py"})
        changes = ChangeSet(
            modified=("app.py", "other.py"),
            added=(),
            deleted=(),
        )

        decision = policy.validate(changes, 2)

        self.assertFalse(decision.ok)
        self.assertIn("Unrelated files", decision.reason)

    def test_policy_rejects_sensitive_files(self):
        policy = ChangePolicy.create({".env"})
        changes = ChangeSet(
            modified=(".env",),
            added=(),
            deleted=(),
        )

        decision = policy.validate(changes, 1)

        self.assertFalse(decision.ok)
        self.assertIn("Sensitive files", decision.reason)

    def test_policy_rejects_large_diff(self):
        policy = ChangePolicy.create(
            {"app.py"},
            max_diff_lines=1,
        )
        changes = ChangeSet(
            modified=("app.py",),
            added=(),
            deleted=(),
        )

        decision = policy.validate(changes, 2)

        self.assertFalse(decision.ok)
        self.assertIn("Diff is too large", decision.reason)

    def test_policy_rejects_invalid_limits(self):
        policy = ChangePolicy.create({"app.py"}, max_files=0)

        with self.assertRaises(ValueError):
            policy.validate(ChangeSet((), (), ()), 0)


class TestGitInspector(unittest.TestCase):

    def test_non_git_directory_is_handled(self):
        with tempfile.TemporaryDirectory() as directory:
            inspector = GitInspector(Path(directory))

            self.assertFalse(inspector.is_git_repo())
            self.assertEqual(inspector.status_porcelain(), "")
            self.assertEqual(inspector.diff(), "")

    def test_reads_git_status_and_diff(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            write_file(repo / "app.py", "old\n")

            try:
                subprocess.run(
                    ["git", "init"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "config", "user.email", "test@example.com"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "config", "user.name", "Test"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "add", "app.py"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ["git", "commit", "-m", "initial"],
                    cwd=repo,
                    check=True,
                    capture_output=True,
                )
            except FileNotFoundError:
                self.skipTest("git is not available on this host.")

            write_file(repo / "app.py", "new\n")
            inspector = GitInspector(repo)

            self.assertTrue(inspector.is_git_repo())
            self.assertIn("app.py", inspector.status_porcelain())
            diff = inspector.diff()
            self.assertIn("-old", diff)
            self.assertIn("+new", diff)


if __name__ == "__main__":
    unittest.main()
