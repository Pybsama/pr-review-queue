"""Reduce public pull requests to small, comparable snapshots."""

import re
from collections.abc import Iterable

# The order is also the display priority. A PR can have several signals.
LABELS = {
    "reply": "Review thread",
    "review": "Standalone review",
    "changes": "Changes requested",
    "conflict": "Merge conflict",
    "failure": "Failed check",
    "comment": "Conversation",
    "cancelled": "Cancelled check",
    "approval": "Workflow needs action",
    "followup": "Thread · author commented later",
    "bot": "Bot comment",
}
RANK = {name: n for n, name in enumerate(LABELS)}
CONCLUSIONS = {
    "ERROR": "failure",
    "FAILURE": "failure",
    "TIMED_OUT": "failure",
    "STARTUP_FAILURE": "failure",
    "CANCELLED": "cancelled",
    "ACTION_REQUIRED": "approval",
}


def _note(last: dict, viewer: str, kind: str) -> dict | None:
    author = last.get("author") or {}
    login = author.get("login") or ""
    if login.casefold() == viewer.casefold():
        return None
    anchor = last["url"].partition("#")[2]
    if kind == "review":
        pattern = r"pullrequestreview-[0-9]+"
        revision = last["lastEditedAt"] or last["submittedAt"]
    else:
        pattern = r"(?:issuecomment-|discussion_r)[0-9]+"
        revision = last["updatedAt"]
    if not re.fullmatch(pattern, anchor):
        raise ValueError("unexpected GitHub comment URL")
    if author.get("__typename") == "Bot" or login.endswith("[bot]"):
        kind = "bot"
    return {"kind": kind, "key": f"{anchor}@{revision}", "anchor": f"#{anchor}"}


def signals(pr: dict, viewer: str) -> list[dict]:
    result = []
    messages = pr["comments"]["nodes"]
    author_comment = ""
    if messages:
        last = messages[-1]
        if (last.get("author") or {}).get("login", "").casefold() == viewer.casefold():
            author_comment = last.get("createdAt", "")
    for thread in pr["reviewThreads"]["nodes"]:
        comments = thread["comments"]["nodes"]
        if thread["isResolved"] or thread["isOutdated"] or not comments:
            continue
        note = _note(comments[-1], viewer, "reply")
        if note:
            # A summary reply can cover several threads. Only a reviewer can confirm that.
            if note["kind"] == "reply" and author_comment > comments[-1]["updatedAt"]:
                note["kind"] = "followup"
            result.append(note)
    if messages and (message := _note(messages[-1], viewer, "comment")):
        result.append(message)
    for review in pr["latestReviews"]["nodes"]:
        # Inline comments are already represented by their threads.
        if review["state"] == "COMMENTED" and review["comments"]["totalCount"] == 0:
            if note := _note(review, viewer, "review"):
                result.append(note)
    if pr.get("reviewDecision") == "CHANGES_REQUESTED":
        result.append({"kind": "changes", "key": "changes", "anchor": ""})
    if pr.get("mergeable") == "CONFLICTING":
        result.append({"kind": "conflict", "key": "conflict", "anchor": ""})

    commits = pr["commits"]["nodes"]
    rollup = commits[-1]["commit"].get("statusCheckRollup") if commits else None
    for check in rollup["contexts"]["nodes"] if rollup else []:
        if check["__typename"] == "CheckRun":
            if check["status"] != "COMPLETED":
                continue
            state, name = check["conclusion"], check["name"]
            ref = check["id"]
        else:
            state, name = check["state"], check["context"]
            ref = name
        if kind := CONCLUSIONS.get(state):
            result.append(
                {
                    "kind": kind,
                    "key": f"{pr['headRefOid']}:{ref}:{state}",
                    "anchor": "/checks",
                    "name": name,
                }
            )
    return sorted(result, key=lambda event: RANK[event["kind"]])


def collect(pulls: Iterable[dict], viewer: str) -> dict:
    items = []
    for pr in pulls:
        repo = pr["repository"]
        if repo["isArchived"] or repo["visibility"] != "PUBLIC":
            continue
        items.append(
            {
                "repo": repo["nameWithOwner"],
                "number": pr["number"],
                "title": pr["title"],
                "draft": pr["isDraft"],
                "head": pr["headRefOid"],
                "signals": signals(pr, viewer),
            }
        )
    return {"version": 2, "viewer": viewer, "items": items}


def _visible(snapshot, include_bots, show_all, excluded):
    for item in snapshot["items"]:
        if item["repo"].casefold() in excluded or (item["draft"] and not show_all):
            continue
        events = [e for e in item["signals"] if include_bots or e["kind"] != "bot"]
        if events or show_all:
            yield {**item, "signals": events}


def compare(
    current: dict,
    previous: dict | None = None,
    *,
    include_bots: bool = False,
    show_all: bool = False,
    exclude: Iterable[str] = (),
) -> list[dict]:
    """Report signals absent from the previous snapshot. Disappearance is ambiguous."""
    options = (include_bots, show_all, {r.casefold() for r in exclude})
    seen = {}
    if previous is not None:
        if current["viewer"].casefold() != previous["viewer"].casefold():
            raise ValueError("snapshot viewer does not match")
        for row in _visible(previous, *options):
            seen[row["repo"].casefold(), row["number"]] = {
                (e["kind"], e["key"]) for e in row["signals"]
            }

    rows = []
    for item in _visible(current, *options):
        key = (item["repo"].casefold(), item["number"])
        if key in seen:
            item["signals"] = [e for e in item["signals"] if (e["kind"], e["key"]) not in seen[key]]
            if not item["signals"]:
                continue
        rows.append(item)
    return sorted(
        rows,
        key=lambda r: (
            min((RANK[e["kind"]] for e in r["signals"]), default=len(RANK)),
            r["repo"].casefold(),
            r["number"],
        ),
    )
