import unittest
from unittest.mock import patch

from test_queue import check, pull, review, thread

from pr_review_queue.github import fetch


def page(rows, after=None):
    return {"nodes": rows, "pageInfo": {"hasNextPage": bool(after), "endCursor": after}}


def response(rows, after=None, viewer="dev"):
    return {"viewer": {"login": viewer}, "search": page(rows, after)}


class FetchTests(unittest.TestCase):
    def test_latest_review_per_reviewer_can_span_pages(self):
        p = pull()
        p["id"] = "PR-7"
        p["latestReviews"] = page([review(state="APPROVED")], "more-reviews")
        replies = [response([p]), {"node": {"latestReviews": page([review("second")])}}]
        with patch("pr_review_queue.github.request", side_effect=replies) as call:
            result = fetch()
            self.assertEqual(call.call_count, 2)
            self.assertEqual(call.call_args.kwargs, {"id": "PR-7", "after": "more-reviews"})
            for request in call.call_args_list:
                self.assertIn("latestReviews", request.args[0])
                self.assertNotIn("body", request.args[0])
            self.assertEqual(result["items"][0]["signals"][0]["anchor"], "#pullrequestreview-23")

    def test_nested_pages_and_public_only(self):
        p = pull()
        p["id"] = "PR-7"
        p["reviewThreads"] = page([thread(resolved=True)], "threads")
        p["commits"]["nodes"][0]["commit"].update(
            id="commit7", statusCheckRollup={"contexts": page([check("SUCCESS")], "runs")}
        )
        answers = [
            response([p], "next"),
            {"node": {"reviewThreads": page([thread()])}},
            {"node": {"statusCheckRollup": {"contexts": page([check("FAILURE")])}}},
            response([]),
        ]
        with patch("pr_review_queue.github.request", side_effect=answers) as call:
            data = fetch()
            self.assertEqual(call.call_count, 4)
            self.assertIn("is:public", call.call_args_list[0].args[0])
            self.assertEqual({s["kind"] for s in data["items"][0]["signals"]}, {"reply", "failure"})

    def test_refuse_user_change_and_stalled_pagination(self):
        with patch(
            "pr_review_queue.github.request",
            side_effect=[response([], "a"), response([], viewer="stranger")],
        ):
            with self.assertRaisesRegex(ValueError, "viewer"):
                fetch()
        with patch("pr_review_queue.github.request", return_value=response([], "stuck")):
            with self.assertRaisesRegex(ValueError, "cursor"):
                fetch()

    def test_search_cap_rejects_incomplete_result(self):
        data = response([])
        data["search"]["issueCount"] = 1001
        with patch("pr_review_queue.github.request", return_value=data):
            with self.assertRaisesRegex(ValueError, "1,000"):
                fetch()

    def test_missing_rows_are_not_saved(self):
        data = response([])
        data["search"]["issueCount"] = 2
        with patch("pr_review_queue.github.request", return_value=data):
            with self.assertRaisesRegex(ValueError, "count"):
                fetch()
