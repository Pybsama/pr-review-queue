import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_queue import pull, review, thread

from pr_review_queue.cli import main
from pr_review_queue.core import collect


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "current.json"
        self.data = collect([pull([thread()])], "dev")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(arg) for arg in args])
        return code, out.getvalue(), err.getvalue()

    def test_offline_and_same_path_rollover(self):
        with patch("pr_review_queue.cli.fetch", return_value=self.data) as fetch:
            code, out, err = self.run_cli("--save", self.path, "--json", "--fail-on-attention")
            self.assertEqual((code, err), (1, ""))
            self.assertEqual(json.loads(out)[0]["repo"], "example/reader")
            code, out, err = self.run_cli("--input", self.path, "--since", self.path, "--json")
            self.assertEqual((code, json.loads(out), err), (0, [], ""))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(
                self.run_cli("--since", self.path, "--save", self.path, "--fail-on-attention")[0], 0
            )

    def test_failing_request_keeps_old_snapshot(self):
        self.path.write_text("sentinel", encoding="utf-8")
        with patch("pr_review_queue.cli.fetch", side_effect=ValueError("partial result")):
            code, out, err = self.run_cli("--save", self.path)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("partial result", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "sentinel")

    def test_standalone_reviews_across_snapshot_versions(self):
        old = self.path.with_name("old.json")
        old.write_text(json.dumps(dict(collect([pull()], "dev"), version=1)))
        current = collect([pull(reviews=[review()])], "dev")
        with patch("pr_review_queue.cli.fetch", return_value=current):
            code, out, err = self.run_cli(
                "--since", old, "--save", self.path, "--fail-on-attention"
            )
        self.assertEqual((code, err), (1, ""))
        self.assertIn(
            "[Standalone review](https://github.com/example/reader/pull/7#pullrequestreview-23)",
            out,
        )
        code, out, err = self.run_cli("--input", self.path, "--since", self.path)
        self.assertEqual((code, out, err), (0, "No new signals.\n", ""))
        current["items"][0]["signals"][0]["anchor"] += "/other"
        self.path.write_text(json.dumps(current))
        self.assertEqual(self.run_cli("--input", self.path)[0], 2)

    def test_render_escape_and_deep_link(self):
        self.data["items"][0]["title"] = "<img>|[link](x)\n# Heading"
        self.path.write_text(json.dumps(self.data))
        code, out, err = self.run_cli("--input", self.path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("https://github.com/example/reader/pull/7#discussion_r12", out)
        self.assertNotIn("<img>", out)
        self.assertNotIn("[link](x)", out)
        self.assertNotIn("\n# Heading", out)

    def test_invalid_snapshots_are_diagnosed(self):
        for value in [
            {},
            None,
            {"version": 99},
            "broken",
            {"version": 1, "viewer": "dev", "items": [{}]},
        ]:
            self.path.write_text(json.dumps(value))
            code, out, err = self.run_cli("--input", self.path)
            self.assertEqual((code, out), (2, ""))
            self.assertNotIn("Traceback", err)
        self.data["items"][0]["signals"][0]["anchor"] = ") [click](https://example.org"
        self.path.write_text(json.dumps(self.data))
        self.assertEqual(self.run_cli("--input", self.path)[0], 2)

    def test_sample_report(self):
        samples = Path(__file__).resolve().parents[1] / "examples"
        code, out, err = self.run_cli(
            "--input", samples / "after.json", "--since", samples / "before.json"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, (samples / "report.md").read_text(encoding="utf-8"))

    def test_bad_previous_file_does_not_trigger_network(self):
        with patch("pr_review_queue.cli.fetch") as fetch:
            code, _, _ = self.run_cli("--since", self.path)
            self.assertEqual(code, 2)
            fetch.assert_not_called()
