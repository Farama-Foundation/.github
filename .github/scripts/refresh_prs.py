"""Spread weekly PR branch updates across the 168 hours of the UTC week."""

import datetime as dt
import json
import os
import subprocess
import sys
import time

# Allocate more hours to larger backlogs. Keep these stable between weeks.
WEIGHTS = {
    "Gymnasium": 30, "PettingZoo": 32, "Minari": 11, "Gymnasium-Robotics": 14,
    "MAgent2": 4, "Metaworld": 6, "Minigrid": 10, "MOMAland": 7,
    "MO-Gymnasium": 5, "Shimmy": 4, "Arcade-Learning-Environment": 10,
    "HighwayEnv": 10, "MPE2": 1, "Stable-Retro": 8, "ViZDoom": 5,
    "Procgen2": 9, "Celshast": 1, "farama.org": 1,
}
# Interleave the repositories instead of assigning consecutive blocks.
SLOTS = sorted(
    ((group + 0.5) / count, repo, group)
    for repo, count in WEIGHTS.items() for group in range(count)
)


def scheduled_slot(created):
    stamp = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
    # Round down to the most recent :37 tick, including across midnight.
    tick = stamp.astimezone(dt.timezone.utc) - dt.timedelta(minutes=37)
    return tick.weekday() * 24 + tick.hour


def api(path, update_sha=None, *, comment=None):
    args = ["gh", "api", path]
    if update_sha:
        args.extend(["-X", "PUT", "-f", f"expected_head_sha={update_sha}"])
    elif comment is not None:
        args.extend(["-X", "POST", "-f", f"body={comment}"])
    stderr = subprocess.PIPE if update_sha else None
    return json.loads(subprocess.check_output(args, text=True, timeout=45, stderr=stderr))


def candidates(repo, group):
    page = 1
    while True:
        rows = api(f"repos/Farama-Foundation/{repo}/pulls?state=open&sort=created"
                   f"&direction=asc&per_page=100&page={page}")
        for row in rows:
            if row["number"] % WEIGHTS[repo] == group:
                yield row["number"]
        if len(rows) < 100:
            return
        page += 1


REMINDER = "<!-- farama-pr-refresh-workflow-reminder -->"


def remind_contributor(root, number, author):
    path = f"{root}/issues/{number}/comments"
    page = 1
    while True:
        comments = api(f"{path}?per_page=100&page={page}")
        if any(c["user"]["login"] == "farama-pr-refresh[bot]" and REMINDER in (c["body"] or "")
               for c in comments):
            return
        if len(comments) < 100:
            break
        page += 1

    api(path, comment=(
        f"@{author} GitHub blocked the automatic update because it would change a workflow "
        "file on your fork. Please click **Update branch** on this PR. If the button "
        "is unavailable, merge the base branch into your PR branch or rebase your PR branch "
        "onto the base branch, then push your changes.\n\n"
        f"{REMINDER}"
    ))


def refresh(repo, number, apply):
    root = f"repos/Farama-Foundation/{repo}"
    path = f"{root}/pulls/{number}"
    for delay in (0, 2, 5, 10):
        if delay:
            time.sleep(delay)
        pr = api(path)
        if pr["state"] != "open" or not pr["head"]["repo"]:
            return "closed or source removed"
        if pr["mergeable"] is not None:
            break
    if pr["mergeable"] is None:
        raise RuntimeError("GitHub could not determine mergeability")
    if not pr["mergeable"]:
        return "merge conflict"
    head, base = pr["head"], pr["base"]
    fork = head["repo"]["id"] != base["repo"]["id"]
    if fork and not pr["maintainer_can_modify"]:
        return "fork does not allow maintainer edits"
    # Check ancestry even when branch protections label the PR 'blocked'.
    comparison = api(f"{root}/compare/{base['sha']}...{head['sha']}?per_page=1")
    if comparison["behind_by"] == 0:
        return "current"
    if not apply:
        return "would update"
    # GitHub checks the source SHA again and rejects conflicting updates.
    try:
        api(f"{path}/update-branch", head["sha"])
    except subprocess.CalledProcessError as exc:
        message = (exc.stderr or "").strip()
        if (fork and message.startswith("gh: refusing to allow a GitHub App to create or update workflow `")
                and message.endswith("` without `workflows` permission (HTTP 403)")):
            print(f"::warning::{repo}#{number}: GitHub blocked a workflow change on the fork. "
                  "The contributor may need to sync their fork.")
            remind_contributor(root, number, pr["user"]["login"])
            return "skipped due to fork workflow permissions"
        if message:
            print(message, file=sys.stderr)
        raise
    return "update requested"


def plan():
    if os.environ["GITHUB_EVENT_NAME"] == "schedule":
        slot = scheduled_slot(os.environ["RUN_CREATED"])
    else:
        slot = int(os.environ["PREVIEW_SLOT"])
    if not 0 <= slot < len(SLOTS):
        raise SystemExit("Invalid weekly slot")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"slot={slot}", file=out)
        print(f"repo={SLOTS[slot][1]}", file=out)


def main():
    if sys.argv[1:] == ["--plan"]:
        return plan()
    if not os.environ.get("GH_TOKEN"):
        raise SystemExit("Missing installation token")
    apply = os.environ["GITHUB_EVENT_NAME"] == "schedule"
    slot = int(os.environ["WEEKLY_SLOT"])
    _, repo, group = SLOTS[slot]
    print(f"Slot {slot}: {repo}, group {group + 1}/{WEIGHTS[repo]}, apply={apply}")
    failed = False
    for number in candidates(repo, group):
        try:
            result = refresh(repo, number, apply)
            print(f"{repo}#{number}: {result}")
        except (RuntimeError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            print(f"::error::{repo}#{number}: {exc}")
            failed = True
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
