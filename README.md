# PR Review Queue

[简体中文](README.zh-CN.md) · [Sample report](examples/report.md) · [MIT](LICENSE)

Find new review comments, merge conflicts and failing checks across your open public pull requests on GitHub. Run the command before a review session, save a snapshot, then ask what changed when you come back.

| Pull request | Title | New signals |
| --- | --- | --- |
| example/reader#7 | Keep line endings when reading stdin | Review thread |
| example/builder#24 | Run tests on macOS | Failed check |

In this example, the reader PR already had a merge conflict yesterday. Today's report links to the new review comment and the builder's failed check. The unchanged conflict stays in the full report.

## Install and try it offline

Use Python 3.11 or newer. The installed tool has no Python runtime dependencies. Run these commands from the repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
pr-review-queue --input examples/after.json --since examples/before.json
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1` in PowerShell. The example pull requests are fictional.

## Review your pull requests

Live mode reads GitHub.com through the [GitHub CLI](https://cli.github.com/). Sign in with `gh auth login` if needed. The tool issues GraphQL queries only. It never posts comments, changes branches or starts workflows.

```sh
# Save the full snapshot and print the current queue.
pr-review-queue --save queue.json

# On your next run, report new signals and replace the baseline.
pr-review-queue --since queue.json --save queue.json

# Inspect the saved state again without contacting GitHub.
pr-review-queue --input queue.json --all --include-bots
```

Use separate paths for `--save` and `--since` if you want to retain history. A failed fetch leaves the previous snapshot in place. Keep snapshots outside shared repositories. They contain your login, public PR titles and numbers, head commits, and check or comment identifiers. Comment bodies and credentials are never requested as report fields.

## Reading the report

- A **review thread** is open, current and ends with someone else's comment. If your latest general comment came later, the report marks that timing separately. A general reply can cover several threads, so check the linked conversation before replying again.
- A **standalone review** links to a reviewer's latest submission when they chose Comment and left no inline comments. This catches feedback that never opened a thread. It can include acknowledgements or feedback you have already addressed. Check the linked review before replying.
- **Conversation** refers to the last general PR comment when someone else wrote it. **Changes requested** follows the PR's current review decision.
- **Merge conflict** requires an explicit conflicting result. GitHub can return an unknown merge state while calculating it.
- **Failed check**, **cancelled check** and **workflow needs action** stay separate. The report uses the statuses GitHub exposes for the latest commit. A workflow that never created a check can be missing. A quiet row doesn't guarantee passing CI.
- A link with a count opens the first item in that group. Use `--json` to see every signal, including check names and comment anchors.

Live refreshes write version 2 snapshots. You can still read version 1 with `--input` and `--since`. The first comparison against a version 1 snapshot shows previously untracked standalone reviews. Later comparisons report new or edited reviews. Keep a separate snapshot if you also run version 0.1.0 of the CLI, which only reads version 1.

By default, drafts, bot comments and rows without signals are hidden. `--all` includes drafts and quiet rows. Add `--include-bots` for bot comments. Repeat `--exclude owner/repo` to hide repositories managed elsewhere. These options filter the report. A snapshot still includes all fetched public PRs.

## Comparing runs

`--since` compares signals by repository, PR number and event identity. A new comment or an edit to the last comment can reappear. A new head commit makes a failing check worth revisiting. An unchanged conflict stays quiet. A PR disappearing from search could have been merged, closed or become unavailable, so the tool leaves its outcome unspecified.

The search covers open public PRs authored by the active GitHub.com account in unarchived repositories. Search indexing can lag. The command stops if the count is inconsistent, the account changes during pagination or the search exceeds 1,000 PRs. Retry later if results changed during a scan.

Exit status is 0 on success. With `--fail-on-attention` a nonempty set of reported signals returns 1. Input, network and command errors return 2. `--json` prints filtered rows. Use the file produced by `--save` as snapshot input.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

Tests use synthetic data and run offline. Bug reports are most useful with a small anonymized fixture and the expected report.
