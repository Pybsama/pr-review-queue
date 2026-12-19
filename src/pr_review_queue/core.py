"""Reduce public pull requests to small, comparable snapshots."""

import re
from collections.abc import Iterable

# The order is also the display priority. A PR can have several signals.
LABELS = {
    "reply": "Review thread",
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


def _note(connection: dict, viewer: str, kind: str) -> dict | None:
    if not connection["nodes"]:
        return None
    last = connection["nodes"][-1]
    author = last.get("author") or {}
    login = author.get("login") or ""
    if login.casefold() == viewer.casefold():
        return None
    if author.get("__typename") == "Bot" or login.endswith("[bot]"):
        kind = "bot"
    anchor = last["url"].partition("#")[2]
    if not re.fullmatch(r"(?:issuecomment-|discussion_r)[0-9]+", anchor):
        raise ValueError("unexpected GitHub comment URL")
    return {"kind": kind, "key": f"{anchor}@{last['updatedAt']}", "anchor": f"#{anchor}"}


def signals(pr: dict, viewer: str) -> list[dict]:
    result = []
    messages = pr["comments"]["nodes"]
    author_comment = ""
    if messages:
        last = messages[-1]
        if (last.get("author") or {}).get("login", "").casefold() == viewer.casefold():
            author_comment = last.get("createdAt", "")
    for thread in pr["reviewThreads"]["nodes"]:
        if thread["isResolved"] or thread["isOutdated"]:
            continue
        note = _note(thread["comments"], viewer, "reply")
        if note:
            # A summary reply can cover several threads. Only a reviewer can confirm that.
            if (
                note["kind"] == "reply"
                and author_comment > thread["comments"]["nodes"][-1]["updatedAt"]
            ):
                note["kind"] = "followup"
            result.append(note)
    if message := _note(pr["comments"], viewer, "comment"):
        result.append(message)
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


def _revision(item):
    return item["repo"].casefold(), item["number"], item["head"]


def collect(pulls: Iterable[dict], viewer: str, *, previous: dict | None = None) -> dict:
    conflicts = set()
    if previous is not None and previous["viewer"].casefold() == viewer.casefold():
        conflicts = {
            _revision(row)
            for row in previous["items"]
            if row.get("pending_conflict") or any(s["kind"] == "conflict" for s in row["signals"])
        }

    items = []
    for pr in pulls:
        repo = pr["repository"]
        if repo["isArchived"] or repo["visibility"] != "PUBLIC":
            continue
        # Remember a past conflict while GitHub recalculates mergeability.
        # It belongs in the snapshot history, never in the current signals.
        history = {}
        if pr.get("mergeable") == "UNKNOWN":
            revision = repo["nameWithOwner"].casefold(), pr["number"], pr["headRefOid"]
            if revision in conflicts:
                history["pending_conflict"] = True
        items.append(
            {
                **history,
                "repo": repo["nameWithOwner"],
                "number": pr["number"],
                "title": pr["title"],
                "draft": pr["isDraft"],
                "head": pr["headRefOid"],
                "signals": signals(pr, viewer),
            }
        )
    return {"version": 1, "viewer": viewer, "items": items}


def _visible(snapshot, include_bots, show_all, excluded):
    for item in snapshot["items"]:
        if item["repo"].casefold() in excluded or (item["draft"] and not show_all):
            continue
        events = [e for e in item["signals"] if include_bots or e["kind"] != "bot"]
        if events or show_all:
            row = {**item, "signals": events}
            row.pop("pending_conflict", None)
            yield row


def _event_id(event: dict) -> tuple[str, str]:
    # A later summary by the author changes how the same review is displayed.
    kind = event["kind"]
    return ("reply" if kind == "followup" else kind, event["key"])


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
    pending = set()
    if previous is not None:
        if current["viewer"].casefold() != previous["viewer"].casefold():
            raise ValueError("snapshot viewer does not match")
        # Display filters apply to the current queue. Draft history still counts.
        for row in previous["items"]:
            seen[row["repo"].casefold(), row["number"]] = {_event_id(e) for e in row["signals"]}
            if row.get("pending_conflict"):
                pending.add(_revision(row))

    rows = []
    for item in _visible(current, *options):
        key = (item["repo"].casefold(), item["number"])
        if key in seen:
            known = seen[key]
            if _revision(item) in pending:
                known = known | {("conflict", "conflict")}
            item["signals"] = [e for e in item["signals"] if _event_id(e) not in known]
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
