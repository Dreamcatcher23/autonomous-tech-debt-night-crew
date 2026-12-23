import os
import tempfile
import unittest
from pathlib import Path

from src.orchestrator.models import SonarIssue
from src.remediation.context import (
    ContextRetrievalError,
    ContextRetriever,
)


def make_issue(
    relative_path: str = "app.py",
    line: int | None = 15,
) -> SonarIssue:
    return SonarIssue(
        key="issue-1",
        rule="python:S1234",
        severity="MAJOR",
        issue_type="CODE_SMELL",
        component=f"project:{relative_path}",
        project="project",
        message="Test issue",
        relative_path=relative_path,
        line=line,
    )


class TestContextRetriever(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_directory.name)
        self.file = self.repo / "app.py"
        self.file.write_text(
            "\n".join(f"line {number}" for number in range(1, 31)),
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_retrieves_snippet_around_issue_line(self):
        retriever = ContextRetriever(
            self.repo,
            context_radius=2,
            max_lines=10,
        )

        context = retriever.retrieve(make_issue(line=15))

        self.assertEqual(context.file_path, "app.py")
        self.assertEqual(context.start_line, 13)
        self.assertEqual(context.end_line, 17)
        self.assertEqual(context.total_lines, 30)
        self.assertIn("line 15", context.content)
        self.assertIn("15: line 15", context.numbered_content())
        self.assertEqual(len(context.sha256), 64)

    def test_issue_without_line_returns_file_start(self):
        retriever = ContextRetriever(
            self.repo,
            max_lines=5,
        )

        context = retriever.retrieve(make_issue(line=None))

        self.assertEqual(context.start_line, 1)
        self.assertEqual(context.end_line, 5)

    def test_max_lines_caps_large_context(self):
        retriever = ContextRetriever(
            self.repo,
            context_radius=20,
            max_lines=10,
        )

        context = retriever.retrieve(make_issue(line=15))

        self.assertEqual(context.end_line - context.start_line + 1, 10)
        self.assertLessEqual(context.start_line, 15)
        self.assertGreaterEqual(context.end_line, 15)

    def test_missing_relative_path_is_rejected(self):
        retriever = ContextRetriever(self.repo)

        with self.assertRaises(ContextRetrievalError):
            retriever.retrieve(make_issue(relative_path=""))

    def test_missing_file_is_rejected(self):
        retriever = ContextRetriever(self.repo)

        with self.assertRaises(ContextRetrievalError):
            retriever.retrieve(make_issue(relative_path="missing.py"))

    def test_traversal_path_is_rejected(self):
        retriever = ContextRetriever(self.repo)

        with self.assertRaises(ContextRetrievalError):
            retriever.retrieve(make_issue(relative_path="../outside.py"))

    def test_sensitive_path_is_rejected(self):
        retriever = ContextRetriever(self.repo)

        for path in (".env", "secrets/token.txt", "private.key"):
            with self.subTest(path=path):
                with self.assertRaises(ContextRetrievalError):
                    retriever.retrieve(make_issue(relative_path=path))

    def test_large_file_is_rejected(self):
        retriever = ContextRetriever(
            self.repo,
            max_file_bytes=10,
        )

        with self.assertRaises(ContextRetrievalError):
            retriever.retrieve(make_issue())

    def test_binary_file_is_rejected(self):
        binary = self.repo / "binary.py"
        binary.write_bytes(b"abc\x00def")
        retriever = ContextRetriever(self.repo)

        with self.assertRaises(ContextRetrievalError):
            retriever.retrieve(make_issue(relative_path="binary.py"))

    def test_empty_file_is_handled(self):
        empty = self.repo / "empty.py"
        empty.write_text("", encoding="utf-8")
        retriever = ContextRetriever(self.repo)

        context = retriever.retrieve(
            make_issue(relative_path="empty.py", line=1)
        )

        self.assertEqual(context.start_line, 1)
        self.assertEqual(context.end_line, 0)
        self.assertEqual(context.content, "")
        self.assertEqual(context.total_lines, 0)

    def test_symlink_escape_is_rejected(self):
        outside = Path(self.temp_directory.name).parent / (
            "outside-nightcrew-test.py"
        )
        outside.write_text("outside", encoding="utf-8")
        link = self.repo / "link.py"

        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are not available on this host.")

        retriever = ContextRetriever(self.repo)

        try:
            with self.assertRaises(ContextRetrievalError):
                retriever.retrieve(make_issue(relative_path="link.py"))
        finally:
            outside.unlink(missing_ok=True)

    def test_constructor_validation(self):
        with self.assertRaises(NotADirectoryError):
            ContextRetriever(self.repo / "missing")

        with self.assertRaises(ValueError):
            ContextRetriever(self.repo, context_radius=-1)

        with self.assertRaises(ValueError):
            ContextRetriever(self.repo, max_lines=0)

        with self.assertRaises(ValueError):
            ContextRetriever(self.repo, max_file_bytes=0)


if __name__ == "__main__":
    unittest.main()
