"""Refresh or compare PR snapshots from the command line."""

import argparse
import html
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from .core import LABELS, compare
from .github import fetch

REPO = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
ANCHOR = re.compile(r"(?:/checks|#(?:discussion_r|issuecomment-)\d+)?")


def validate(data):
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("expected a version 1 snapshot")
    if not isinstance(data.get("viewer"), str) or not isinstance(data.get("items"), list):
        raise ValueError("invalid snapshot header")
    for item in data["items"]:
        if not (
            isinstance(item, dict)
            and REPO.fullmatch(item["repo"])
            and type(item["number"]) is int
            and item["number"] > 0
            and isinstance(item["title"], str)
            and isinstance(item["head"], str)
            and isinstance(item["draft"], bool)
            and isinstance(item["signals"], list)
            and isinstance(item.get("pending_conflict", False), bool)
        ):
            raise ValueError("invalid pull request in snapshot")
        for signal in item["signals"]:
            if not (
                isinstance(signal, dict)
                and signal["kind"] in LABELS
                and isinstance(signal["key"], str)
                and ANCHOR.fullmatch(signal["anchor"])
            ):
                raise ValueError("invalid signal in snapshot")
    return data


def load(path):
    return validate(json.loads(path.read_text(encoding="utf-8")))


def save(path, data):
    """Replace a snapshot only after its successor has been serialized."""
    temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temp:
            json.dump(data, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def escape(text):
    text = html.escape(" ".join(text.split()), quote=False)
    return re.sub(r"([\\`*_{}\[\]()|~])", r"\\\1", text)


def markdown(rows, delta):
    if not rows:
        return "No new signals." if delta else "No matching pull requests."
    lines = [
        "| Pull request | Title | " + ("New signals" if delta else "Signals") + " |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        repo, n = row["repo"], row["number"]
        link = f"https://github.com/{repo}/pull/{n}"
        groups = Counter(e["kind"] for e in row["signals"])
        labels = []
        for kind, count in groups.items():
            anchor = next(e["anchor"] for e in row["signals"] if e["kind"] == kind)
            suffix = f" ×{count}" if count > 1 else ""
            labels.append(f"[{LABELS[kind]}{suffix}]({link}{anchor})")
        state = "Draft · " if row["draft"] else ""
        title = escape(row["title"])
        lines.append(
            f"| [{repo}#{n}]({link}) | {state}{title} | {', '.join(labels) or 'No signal'} |"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pr-review-queue",
        description="Review open public pull requests authored by your GitHub account.",
    )
    parser.add_argument("--input", type=Path, help="Read a saved snapshot offline")
    parser.add_argument("--save", type=Path, help="Atomically save the full snapshot")
    parser.add_argument("--since", type=Path, help="Only show signals added since this snapshot")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="OWNER/REPO",
        help="Hide this repository (repeatable)",
    )
    parser.add_argument(
        "--all", action="store_true", help="Also show drafts and PRs without signals"
    )
    parser.add_argument("--include-bots", action="store_true", help="Include bot comments")
    parser.add_argument("--json", action="store_true", help="Print the filtered rows as JSON")
    parser.add_argument(
        "--fail-on-attention", action="store_true", help="Exit 1 when the report contains signals"
    )
    args = parser.parse_args(argv)
    try:
        if not all(REPO.fullmatch(v) for v in args.exclude):
            raise ValueError("expected OWNER/REPO after --exclude")
        before = load(args.since) if args.since else None
        current = load(args.input) if args.input else validate(fetch(previous=before))
        rows = compare(
            current, before, include_bots=args.include_bots, show_all=args.all, exclude=args.exclude
        )
        output = (
            json.dumps(rows, ensure_ascii=False, indent=2)
            if args.json
            else markdown(rows, before is not None)
        )
        if args.save:
            save(args.save, current)
        print(output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"pr-review-queue: {exc}", file=sys.stderr)
        return 2
    return int(args.fail_on_attention and any(row["signals"] for row in rows))
