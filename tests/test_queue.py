import json
import unittest

from pr_review_queue.core import collect, compare, signals


def thread(who="maintainer", *, resolved=False, old=False, bot=False, number=12):
    author = {"login": who, "__typename": "Bot" if bot else "User"}
    note = {
        "author": author,
        "url": f"https://github.com/example/reader/pull/7#discussion_r{number}",
        "updatedAt": "2026-05-02T10:00:00Z",
    }
    return {"isResolved": resolved, "isOutdated": old, "comments": {"nodes": [note]}}


def review(who="maintainer", *, number=23, state="COMMENTED", inline=0, bot=False):
    return {
        "author": {"login": who, "__typename": "Bot" if bot else "User"},
        "url": f"https://github.com/example/reader/pull/7#pullrequestreview-{number}",
        "state": state,
        "comments": {"totalCount": inline},
        "submittedAt": "2026-05-02T11:00:00Z",
        "lastEditedAt": None,
    }


def pull(threads=(), checks=(), reviews=()):
    return {
        "number": 7,
        "title": "Preserve line endings",
        "headRefOid": "a" * 40,
        "repository": {
            "nameWithOwner": "example/reader",
            "visibility": "PUBLIC",
            "isArchived": False,
        },
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviewDecision": "REVIEW_REQUIRED",
        "latestReviews": {"nodes": list(reviews), "pageInfo": {"hasNextPage": False}},
        "reviewThreads": {"nodes": list(threads), "pageInfo": {"hasNextPage": False}},
        "comments": {"nodes": []},
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "contexts": {"nodes": list(checks), "pageInfo": {"hasNextPage": False}}
                        }
                    }
                }
            ]
        },
    }


def snapshot(*items):
    return {"version": 1, "viewer": "dev", "items": list(items)}


def check(conclusion, number=21):
    return {
        "__typename": "CheckRun",
        "id": f"check{number}",
        "conclusion": conclusion,
        "status": "COMPLETED",
        "name": "test",
    }


class QueueTests(unittest.TestCase):
    def test_standalone_review_survives_without_a_thread_or_decision(self):
        note = review()
        p = pull(reviews=[dict(note, body="private text")])
        previous = collect([p], "dev")
        self.assertEqual(previous["version"], 2)
        self.assertNotIn("private text", json.dumps(previous))
        (signal,) = compare(previous)[0]["signals"]
        self.assertEqual(signal["kind"], "review")
        self.assertEqual(signal["anchor"], "#pullrequestreview-23")
        p["headRefOid"] = "c" * 40
        self.assertEqual(compare(collect([p], "dev"), previous), [])
        p["latestReviews"]["nodes"][0]["lastEditedAt"] = "2026-05-02T12:00:00Z"
        (edited,) = compare(collect([p], "dev"), previous)[0]["signals"]
        self.assertEqual(edited["anchor"], signal["anchor"])
        self.assertNotEqual(edited["key"], signal["key"])

    def test_review_summary_filters_and_inline_deduplication(self):
        p = pull(
            [thread()],
            reviews=[
                review(inline=1),
                review("DEV"),
                review("other", number=24),
                review("helper", number=25, bot=True),
                *(
                    review(state=s)
                    for s in ("PENDING", "DISMISSED", "APPROVED", "CHANGES_REQUESTED")
                ),
            ],
        )
        data = collect([p], "dev")
        self.assertEqual(
            [e["anchor"] for e in compare(data)[0]["signals"]],
            ["#discussion_r12", "#pullrequestreview-24"],
        )
        self.assertEqual(compare(data, include_bots=True)[0]["signals"][-1]["kind"], "bot")

    def test_only_unanswered_current_threads(self):
        p = pull(
            [
                thread(),
                thread("DEV"),
                thread(old=True),
                thread(resolved=True),
                thread("robot", bot=True),
            ]
        )
        self.assertEqual([x["kind"] for x in signals(p, "dev")], ["reply", "bot"])
        items = collect([p], "dev")
        self.assertEqual([x["kind"] for x in compare(items)[0]["signals"]], ["reply"])
        self.assertEqual(len(compare(items, include_bots=True)[0]["signals"]), 2)

    def test_approval_and_cancelled_are_not_failed_tests(self):
        p = pull(checks=[check("ACTION_REQUIRED"), check("CANCELLED", 22), check("SUCCESS", 23)])
        self.assertCountEqual([x["kind"] for x in signals(p, "dev")], ["approval", "cancelled"])

    def test_delta_keys_include_commit_and_comment_revision(self):
        p = pull([thread()], [check("FAILURE")])
        previous = collect([p], "dev")
        self.assertEqual(compare(previous, previous), [])
        p["headRefOid"] = "b" * 40
        latest = collect([p], "dev")
        self.assertEqual([x["kind"] for x in compare(latest, previous)[0]["signals"]], ["failure"])
        p["reviewThreads"]["nodes"][0]["comments"]["nodes"][0]["updatedAt"] = "2026-05-03T11:20:00Z"
        self.assertEqual(compare(collect([p], "dev"), latest)[0]["signals"][0]["kind"], "reply")

    def test_public_only_and_no_bodies(self):
        private, internal, archived, current = pull(), pull(), pull(), pull()
        private["repository"]["visibility"] = "PRIVATE"
        internal["repository"]["visibility"] = "INTERNAL"
        archived["repository"]["isArchived"] = True
        current["comments"] = thread()["comments"]
        current["comments"]["nodes"][0]["body"] = "never-save-this"
        result = collect([private, internal, archived, current], "dev")
        self.assertEqual(len(result["items"]), 1)
        self.assertNotIn("never-save-this", json.dumps(result))
        self.assertEqual(compare(result)[0]["signals"][0]["kind"], "comment")

    def test_one_pr_can_need_multiple_actions(self):
        p = pull(
            [thread()], [{"__typename": "StatusContext", "context": "build", "state": "ERROR"}]
        )
        p.update(mergeable="CONFLICTING", reviewDecision="CHANGES_REQUESTED")
        self.assertEqual(
            {x["kind"] for x in signals(p, "dev")}, {"reply", "changes", "conflict", "failure"}
        )

    def test_drafts_waiting_and_exclusions(self):
        p = pull([thread()])
        p["isDraft"] = True
        self.assertEqual(compare(collect([p], "dev")), [])
        self.assertEqual(compare(collect([pull()], "dev")), [])
        self.assertEqual(
            compare(collect([pull([thread()])], "dev"), exclude=["Example/Reader"]), []
        )
        self.assertEqual(len(compare(collect([p], "dev"), show_all=True)), 1)

    def test_different_viewers(self):
        with self.assertRaisesRegex(ValueError, "viewer"):
            compare(snapshot(), dict(snapshot(), viewer="other"))

    def test_author_summary_is_context_not_resolution(self):
        p = pull([thread()])
        p["comments"] = {
            "nodes": [{"author": {"login": "dev"}, "createdAt": "2026-05-04T00:00:00Z"}]
        }
        result = signals(p, "dev")
        self.assertEqual(result[0]["kind"], "followup")
        self.assertEqual(result[0]["anchor"], "#discussion_r12")
        p["reviewThreads"]["nodes"][0]["comments"]["nodes"][0]["updatedAt"] = "2026-05-06T00:00:00Z"
        self.assertEqual(signals(p, "dev")[0]["kind"], "reply")
