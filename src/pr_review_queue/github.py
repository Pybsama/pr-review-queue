"""Read public pull requests via the authenticated GitHub CLI."""

import json
import subprocess

from .core import collect

PAGE = "pageInfo {hasNextPage endCursor}"
NOTE = "comments(last:1) {nodes {url createdAt updatedAt author {login __typename}}}"
THREADS = PAGE + " nodes {isOutdated isResolved " + NOTE + "}"
REVIEWS = (
    PAGE
    + """
    nodes {
        url state submittedAt lastEditedAt author {login __typename}
        comments {totalCount}
    }
"""
)
CHECKS = (
    PAGE
    + """
    nodes {
        __typename
        ... on CheckRun {id name status conclusion}
        ... on StatusContext {context state}
    }
"""
)
QUERY = (
    """
query($after:String) {
  viewer {login}
  search(type:ISSUE,query:"is:public is:pr is:open archived:false author:@me sort:created-asc",first:25,after:$after) {
    issueCount
    PAGE
    nodes {
      ... on PullRequest {
        id number title headRefOid isDraft reviewDecision mergeable
        repository {nameWithOwner visibility isArchived}
        NOTE
        latestReviews(first:10) {REVIEWS}
        reviewThreads(first:20) {THREADS}
        commits(last:1) {nodes {commit {
          id statusCheckRollup {contexts(first:40) {CHECKS}}
        }}}
      }
    }
  }
}
""".replace("PAGE", PAGE)
    .replace("NOTE", NOTE)
    .replace("REVIEWS", REVIEWS)
    .replace("THREADS", THREADS)
    .replace("CHECKS", CHECKS)
)
MORE_REVIEWS = """
query($id:ID!,$after:String!) {
  node(id:$id) { ... on PullRequest { latestReviews(first:100,after:$after) {REVIEWS} } }
}
""".replace("REVIEWS", REVIEWS)
MORE_THREADS = """
query($id:ID!,$after:String!) {
  node(id:$id) { ... on PullRequest { reviewThreads(first:100,after:$after) {THREADS} } }
}
""".replace("THREADS", THREADS)
MORE_CHECKS = """
query($id:ID!,$after:String!) {
  node(id:$id) { ... on Commit { statusCheckRollup { contexts(first:100,after:$after) {CHECKS} } } }
}
""".replace("CHECKS", CHECKS)


def request(query, **variables):
    cmd = ["gh", "api", "graphql", "--hostname", "github.com", "-f", "query=" + query]
    for key, value in variables.items():
        cmd.extend(["-f", key + "=" + value])
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=90)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "gh api graphql failed")
    answer = json.loads(result.stdout)
    if answer.get("errors"):
        raise ValueError(answer["errors"][0]["message"])
    return answer["data"]


def _cursor(connection, seen):
    page = connection["pageInfo"]
    if not page["hasNextPage"]:
        return None
    value = page["endCursor"]
    if not value or value in seen:
        raise ValueError("missing or repeated GitHub cursor")
    seen.add(value)
    return value


def _expand(first, read_page):
    page = first
    seen = set()
    while cursor := _cursor(page, seen):
        page = read_page(cursor)
        first["nodes"].extend(page["nodes"])


def _complete(pr):
    _expand(
        pr["latestReviews"],
        lambda cursor: request(MORE_REVIEWS, id=pr["id"], after=cursor)["node"]["latestReviews"],
    )
    _expand(
        pr["reviewThreads"],
        lambda cursor: request(MORE_THREADS, id=pr["id"], after=cursor)["node"]["reviewThreads"],
    )
    commits = pr["commits"]["nodes"]
    if not commits:
        return
    commit = commits[-1]["commit"]
    if rollup := commit.get("statusCheckRollup"):
        _expand(
            rollup["contexts"],
            lambda cursor: request(MORE_CHECKS, id=commit["id"], after=cursor)["node"][
                "statusCheckRollup"
            ]["contexts"],
        )


def fetch():
    """Abort rather than save a truncated snapshot."""
    viewer = None
    seen = set()
    variables = {}
    pulls = {}
    while True:
        data = request(QUERY, **variables)
        login = data["viewer"]["login"]
        if viewer is not None and viewer != login:
            raise ValueError("GitHub viewer changed during pagination")
        viewer = login
        page = data["search"]
        if page.get("issueCount", 0) > 1000:
            raise ValueError(
                "GitHub search stops at 1,000 results. Cannot save an incomplete snapshot."
            )
        for pr in page["nodes"]:
            _complete(pr)
            pulls[pr["id"]] = pr
        after = _cursor(page, seen)
        if not after:
            break
        variables = {"after": after}
    if page.get("issueCount", len(pulls)) != len(pulls):
        raise ValueError("PR count changed during pagination. Retry the refresh.")
    return collect(pulls.values(), viewer)
