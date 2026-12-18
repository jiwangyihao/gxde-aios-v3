#!/usr/bin/env python3
"""Linux SDK parallelism boundaries; no upstream sources or host configuration."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "linux_sdk_builder", Path(__file__).resolve().parents[1] / "build-sdk.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ParallelJobs(unittest.TestCase):
    def test_default_uses_all_process_available_cpus_without_eight_core_cap(self):
        with patch.object(builder.os, "sched_getaffinity", return_value=set(range(16))), \
                patch.object(builder.os, "cpu_count", side_effect=AssertionError("unneeded CPU query")):
            self.assertEqual(builder.default_jobs(), 16)

    def test_affinity_limit_and_single_cpu(self):
        for available in ({2, 5, 9}, {7}, set()):
            with self.subTest(available=available), \
                    patch.object(builder.os, "sched_getaffinity", return_value=available), \
                    patch.object(builder.os, "cpu_count", return_value=64):
                self.assertEqual(builder.default_jobs(), max(1, len(available)))

    def test_unavailable_affinity_falls_back_to_cpu_count(self):
        for error in (AttributeError("unavailable"), OSError("unavailable")):
            for count, expected in ((32, 32), (1, 1), (None, 1), (0, 1), (-2, 1)):
                with self.subTest(error=type(error).__name__, count=count), \
                        patch.object(builder.os, "sched_getaffinity", side_effect=error), \
                        patch.object(builder.os, "cpu_count", return_value=count):
                    self.assertEqual(builder.default_jobs(), expected)

    def invocation(self, root, jobs):
        return [str(Path(builder.__file__)),
                "--gxtk7-source", str(root / "gxtk7"),
                "--bernese-source", str(root / "bernese"),
                "--prefix", str(root / "sdk"),
                "--work-dir", str(root / "work"), *jobs]

    def test_invalid_explicit_jobs_fail_before_creating_outputs(self):
        for jobs in (("--jobs", "0"), ("--jobs", "-3"), ("--jobs", "not-an-int"),
                     ("--jobs", "1.5"), ("--jobs", ""), ("--jobs",)):
            with self.subTest(jobs=jobs), tempfile.TemporaryDirectory(prefix="sdk-jobs-") as directory:
                root = Path(directory)
                error = io.StringIO()
                with patch.object(sys, "argv", self.invocation(root, jobs)), \
                        patch.object(builder, "default_jobs", side_effect=AssertionError("explicit jobs")), \
                        contextlib.redirect_stderr(error):
                    with self.assertRaises(SystemExit) as failure:
                        builder.main()
                self.assertEqual(failure.exception.code, 2)
                self.assertIn("--jobs", error.getvalue())
                self.assertFalse((root / "sdk").exists())
                self.assertFalse((root / "work").exists())

    def test_explicit_positive_jobs_skip_automatic_detection(self):
        for jobs in (1, 3, 32):
            with self.subTest(jobs=jobs), tempfile.TemporaryDirectory(prefix="sdk-jobs-") as directory:
                root = Path(directory)
                with patch.object(sys, "argv", self.invocation(root, ["--jobs", str(jobs)])), \
                        patch.object(builder, "default_jobs", side_effect=AssertionError("explicit jobs")), \
                        patch.object(builder.shutil, "which", return_value=None):
                    with self.assertRaisesRegex(ValueError, "Required build tool is missing: git"):
                        builder.main()
                self.assertFalse((root / "sdk").exists())
                self.assertFalse((root / "work").exists())


if __name__ == "__main__":
    unittest.main()
