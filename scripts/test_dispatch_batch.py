#!/usr/bin/env python3
"""Offline validation tests for the batch manifest parser."""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest

from dispatch_batch import REQUIRED, load_cases


class ManifestTests(unittest.TestCase):
    def write_manifest(self, rows: list[dict]) -> Path:
        directory = Path(tempfile.mkdtemp())
        path = directory / "commits.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=REQUIRED)
            writer.writeheader()
            writer.writerows(rows)
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        return path

    def row(self, sha: str = "a" * 40, parent: str = "b" * 40) -> dict:
        return {
            "repo": "apache/camel",
            "sha": sha,
            "parent_sha": parent,
            "url": f"https://github.com/apache/camel/commit/{sha}",
            "date": "2026-10-01",
            "committing_author": "Test Author",
            "claude_trailer": "Claude",
            "files_changed": "2",
            "lines_changed": "20",
            "java_files": "2",
            "java_lines_changed": "20",
            "non_test_java_lines_changed": "10",
            "subject": "Representative Java change",
        }

    def test_loads_manifest_and_derives_stable_test_id(self) -> None:
        cases = load_cases(self.write_manifest([self.row()]))
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["test_id"], "case-" + "a" * 12)
        self.assertEqual(cases[0]["url"], f"https://github.com/apache/camel/commit/{'a' * 40}")

    def test_rejects_malformed_commit_sha(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "full 40-character SHAs"):
            load_cases(self.write_manifest([self.row(sha="not-a-sha")]))

    def test_rejects_self_parent(self) -> None:
        sha = "c" * 40
        with self.assertRaisesRegex(RuntimeError, "own parent"):
            load_cases(self.write_manifest([self.row(sha=sha, parent=sha)]))

    def test_rejects_duplicate_commit_sha(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "duplicate commit SHA"):
            load_cases(self.write_manifest([self.row(), self.row()]))

    def test_rejects_mismatched_commit_url(self) -> None:
        row = self.row()
        row["url"] = "https://github.com/apache/camel/commit/" + "d" * 40
        with self.assertRaisesRegex(RuntimeError, "url does not match"):
            load_cases(self.write_manifest([row]))


if __name__ == "__main__":
    unittest.main()
