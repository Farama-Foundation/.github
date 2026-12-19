"""Track CPython feature releases and retirements with the Farama GitHub App."""

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request

FEED = "https://peps.python.org/api/release-cycle.json"
START = dt.date(2026, 12, 19)
PIN = """mutation($id: ID!) {
  pinIssue(input: {issueId: $id}) { issue { id } }
}"""


def milestones(data, today):
    if not data or "3.15" not in data:
        raise ValueError("Unexpected CPython lifecycle feed")
    for version, row in data.items():
        if not re.fullmatch(r"[0-9]+[.][0-9]+", version):
            continue
        status = row["status"]
        if status not in {"bugfix", "security", "end-of-life"}:
            continue
        for kind in ("first_release", "end_of_life"):
            if kind == "end_of_life" and status != "end-of-life":
                continue
            value = row.get(kind)
            if not value or len(value) != 10:
                continue  # A year/month estimate is not a confirmed date.
            day = dt.date.fromisoformat(value)
            if START < day <= today:
                yield version, kind, day


def api(path, **payload):
    args = ["gh", "api", path]
    if payload:
        args.extend(["--input", "-"])
    return json.loads(subprocess.check_output(
        args, input=json.dumps(payload) if payload else None, text=True
    ))


def pages(path):
    for page in range(1, 1001):
        rows = api(f"{path}&per_page=100&page={page}")
        yield from rows
        if len(rows) < 100:
            return
    raise RuntimeError("Incomplete issue history")


def track(repo, issues, bot, apply, version, kind, day):
    release = kind == "first_release"
    title = (f"Add support for Python {version}" if release else
             f"Review support for Python {version} after end of life")
    marker = f"<!-- farama-python:{version}:{kind} -->"
    base = f"repos/Farama-Foundation/{repo}/issues"
    issue = next((i for i in issues if i["user"]["login"] == bot
                  and marker in (i["body"] or "")), None)
    if not issue:
        if any(i["title"].casefold() == title.casefold() for i in issues):
            print(f"{repo}: existing issue with title {title!r}, leaving it alone")
            return
        print(f"{repo}: create and pin {title}")
        if not apply:
            return
        event = "was released" if release else "reached end of life"
        action = ("Verify dependency compatibility and test the new interpreter."
                  if release else
                  "Decide when to retire this interpreter and document any exceptions.")
        body = (
            f"[Python {version}](https://devguide.python.org/versions/) {event} on {day}.\n\n"
            f"- [ ] {action}\n"
            f"- [ ] Check {repo}'s Python requirements, classifiers and dependency bounds.\n"
            "- [ ] Review PR and main CI matrices, wheel builds and installation tests where applicable.\n"
            "- [ ] Update the support policy, documentation and release notes as needed.\n\n"
            f"Close this issue once support is verified or the decision is documented.\n\n{marker}"
        )
        issue = api(base, title=title, body=body)
    if issue["state"] != "open":
        return
    url = issue["html_url"]
    # Successful pins and subsequent manual unpins both end our responsibility.
    if any(e["event"] in {"pinned", "unpinned"} for e in
           pages(f'{base}/{issue["number"]}/events?direction=asc')):
        return
    print(f"Pin {url}")
    if apply:
        result = api("graphql", query=PIN, variables={"id": issue["node_id"]})
        if result["data"]["pinIssue"]["issue"]["id"] != issue["node_id"]:
            raise RuntimeError(f"Could not confirm pin on {url}")


def main():
    with urllib.request.urlopen(FEED, timeout=30) as response:
        events = sorted(milestones(json.load(response), dt.datetime.now(dt.timezone.utc).date()))
    print(f"Tracking {len(events)} Python milestones since {START}")
    if not events:
        return
    bot = os.environ["APP_SLUG"] + "[bot]"
    apply = os.environ.get("APPLY") == "true"
    failed = False
    for repo in os.environ["PYTHON_PROJECTS"].split(","):
        try:
            path = f"repos/Farama-Foundation/{repo}/issues?state=all&since={START}T00:00:00Z"
            issues = [i for i in pages(path) if "pull_request" not in i]
        except Exception as exc:
            print(f"::error::{repo} could not read issues: {exc}")
            failed = True
            continue
        for event in events:
            try:
                track(repo, issues, bot, apply, *event)
            except Exception as exc:
                print(f"::error::{repo} {event[0]} {event[1]}: {exc}")
                failed = True
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
