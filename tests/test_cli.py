import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_queue import pull, thread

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

    def refresh(self, mergeable, *, sha="a", threads=()):
        pr = pull(threads)
        pr.update(id="pr-7", mergeable=mergeable, headRefOid=sha * 40)
        reply = {
            "viewer": {"login": "dev"},
            "search": {"nodes": [pr], "pageInfo": {"hasNextPage": False}},
        }
        args = ["--save", self.path, "--fail-on-attention", "--json"]
        if self.path.exists():
            args.extend(["--since", self.path])
        with patch("pr_review_queue.github.request", return_value=reply):
            code, out, err = self.run_cli(*args)
        self.assertEqual(err, "")
        kinds = [s["kind"] for row in json.loads(out) for s in row["signals"]]
        self.assertEqual(code, int(bool(kinds)))
        return kinds

    def test_waiting_for_mergeability_does_not_repeat_an_unchanged_conflict(self):
        self.assertEqual(self.refresh("CONFLICTING"), ["conflict"])
        self.assertEqual(self.refresh("UNKNOWN"), [])
        self.assertEqual(self.refresh("UNKNOWN", threads=[thread()]), ["reply"])
        code, out, err = self.run_cli("--input", self.path, "--all", "--json")
        self.assertEqual((code, err), (0, ""))
        row = json.loads(out)[0]
        self.assertEqual([s["kind"] for s in row["signals"]], ["reply"])
        self.assertNotIn("pending_conflict", row)
        self.assertEqual(self.refresh("CONFLICTING", threads=[thread()]), [])

    def test_pending_state_cannot_hide_a_new_conflict(self):
        self.assertEqual(self.refresh("UNKNOWN"), [])
        self.assertEqual(self.refresh("CONFLICTING"), ["conflict"])
        self.assertEqual(self.refresh("UNKNOWN"), [])
        self.assertEqual(self.refresh("MERGEABLE"), [])
        self.assertEqual(self.refresh("CONFLICTING"), ["conflict"])
        self.assertEqual(self.refresh("UNKNOWN"), [])
        self.assertEqual(self.refresh("CONFLICTING", sha="b"), ["conflict"])
        self.assertEqual(self.refresh("UNKNOWN", sha="c"), [])
        self.assertEqual(self.refresh("CONFLICTING", sha="c"), ["conflict"])

    def test_pending_conflict_stays_with_one_pr(self):
        known = pull()
        known["mergeable"] = "CONFLICTING"
        before = collect([known], "dev")
        same = pull()
        same.update(mergeable="UNKNOWN")
        same["repository"]["nameWithOwner"] = "Example/Reader"
        other_repo = pull()
        other_repo["repository"]["nameWithOwner"] = "example/fork"
        other_repo["mergeable"] = "UNKNOWN"
        other_number = dict(same, number=8)
        current = collect([other_repo, other_number, same], "Dev", previous=before)
        self.assertEqual(
            [row.get("pending_conflict", False) for row in current["items"]], [False, False, True]
        )
        self.assertNotIn(
            "pending_conflict", collect([same], "stranger", previous=before)["items"][0]
        )

    def test_failing_request_keeps_old_snapshot(self):
        self.path.write_text("sentinel", encoding="utf-8")
        with patch("pr_review_queue.cli.fetch", side_effect=ValueError("partial result")):
            code, out, err = self.run_cli("--save", self.path)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("partial result", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "sentinel")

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
            dict(self.data, items=[dict(self.data["items"][0], pending_conflict="yes")]),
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
