"""Reconcile just the reminder posted by GitHub Actions on the current PR."""

import json
import os
import urllib.request
from urllib.error import HTTPError

root = "https://api.github.com/repos/" + os.environ["GITHUB_REPOSITORY"]
headers = {
    "Authorization": "Bearer " + os.environ["GH_TOKEN"],
    "Content-Type": "application/json",
}
marker = "<!-- farama-environment-version-reminder -->"
label = "no-version-bump-needed"
body = f"""**Environment or wrapper version reminder**

This PR may change environment or wrapper behavior in a way that affects experimental results or reproducibility. A version bump will likely be needed for the release that includes this PR.

Please account for the bump when preparing that release. If behavior is unchanged, a maintainer can apply `{label}` to dismiss this reminder.

{marker}"""


def api(path, method="GET", data=None):
    payload = json.dumps(data).encode() if data else None
    req = urllib.request.Request(
        root + path, method=method, headers=headers, data=payload
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return None if response.status == 204 else json.load(response)


def reconcile(number, sha, remind):
    path = f"/issues/{number}/comments"
    existing = []
    page = 1
    while True:
        items = api(f"{path}?per_page=100&page={page}")
        existing.extend(
            c["id"]
            for c in items
            if c["user"]["login"] == "github-actions[bot]"
            and marker in (c["body"] or "")
        )
        if len(items) < 100:
            break
        page += 1

    pr = api(f"/pulls/{number}")
    if (
        pr["state"] != "open"
        or pr["head"]["sha"] != sha
        or pr["user"]["type"] != "User"
    ):
        return
    muted = pr["draft"] or any(item["name"].lower() == label for item in pr["labels"])
    if remind and not muted:
        if not existing:
            try:
                api("/labels/" + label)
            except HTTPError as error:
                if error.code != 404:
                    raise
                try:
                    api(
                        "/labels",
                        "POST",
                        {
                            "name": label,
                            "color": "c5def5",
                            "description": "No environment or wrapper version change required",
                        },
                    )
                except HTTPError as conflict:
                    if conflict.code != 422:
                        raise
                    api("/labels/" + label)
            api(path, "POST", {"body": body})
        existing = existing[1:]
    for comment_id in existing:
        api(f"/issues/comments/{comment_id}", "DELETE")


if __name__ == "__main__":
    reconcile(
        int(os.environ["PR"]), os.environ["HEAD_SHA"], os.environ["REMIND"] == "true"
    )
