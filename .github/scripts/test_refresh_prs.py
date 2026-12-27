import json
import subprocess
import unittest
from unittest.mock import call, patch

import refresh_prs as job


def pull(mergeable=True, fork=False, editable=False):
    return {"state": "open", "user": {"login": "contributor"}, "mergeable": mergeable, "maintainer_can_modify": editable,
            "base": {"sha": "base", "repo": {"id": 1}},
            "head": {"sha": "head", "repo": {"id": 2 if fork else 1}}}


class RefreshTests(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(len(job.WEIGHTS), 18)
        self.assertEqual(len(job.SLOTS), 168)
        self.assertEqual(job.scheduled_slot("2026-12-21T00:37:00Z"), 0)
        self.assertEqual(job.scheduled_slot("2026-12-21T00:02:00Z"), 167)
        for repo, count in job.WEIGHTS.items():
            groups = [g for _, name, g in job.SLOTS if name == repo]
            self.assertEqual(sorted(groups), list(range(count)))

    @patch("refresh_prs.api")
    def test_pages(self, api):
        rows = [{"number": i} for i in range(1, 104)]
        api.side_effect = [rows[:100], rows[100:]]
        self.assertEqual(list(job.candidates("Minigrid", 1)), list(range(1, 104, 10)))

    @patch("refresh_prs.api")
    def test_no_writes(self, api):
        for pr in [pull(False), pull(fork=True), dict(pull(), state="closed")]:
            api.reset_mock()
            api.return_value = pr
            job.refresh("Minari", 12, True)
            self.assertEqual(api.call_count, 1)
        for behind, apply in [(0, True), (3, False)]:
            api.reset_mock()
            api.side_effect = [pull(), {"behind_by": behind}]
            job.refresh("Minari", 12, apply)
            self.assertEqual(api.call_count, 2)

    @patch("refresh_prs.time.sleep")
    @patch("refresh_prs.api")
    def test_update(self, api, sleep):
        api.side_effect = [pull(None), pull(fork=True, editable=True), {"behind_by": 1}, {}]
        job.refresh("Gymnasium", 17, True)
        self.assertEqual(api.call_args_list[-1],
                         call("repos/Farama-Foundation/Gymnasium/pulls/17/update-branch", "head"))

    @patch("refresh_prs.time.sleep")
    @patch("refresh_prs.api")
    def test_unknown(self, api, sleep):
        api.return_value = pull(None)
        with self.assertRaises(RuntimeError):
            job.refresh("Minari", 20, True)
        self.assertEqual(api.call_count, 4)

    @patch("refresh_prs.subprocess.check_output")
    @patch("refresh_prs.remind_contributor")
    def test_fork_workflow_permission(self, remind, output):
        refusal = ("gh: refusing to allow a GitHub App to create or update workflow "
                   "`.github/workflows/build.yml` without `workflows` permission (HTTP 403)\n")
        for fork, message in [(True, refusal), (False, refusal),
                              (True, "gh: Forbidden (HTTP 403)"),
                              (True, refusal.replace("403", "422"))]:
            with self.subTest(fork=fork, message=message), patch("builtins.print") as log:
                remind.reset_mock()
                output.side_effect = [
                    json.dumps(pull(fork=fork, editable=True)),
                    '{"behind_by": 1}',
                    subprocess.CalledProcessError(1, ["gh"], stderr=message),
                ]
                if fork and message == refusal:
                    result = job.refresh("Minari", 12, True)
                    remind.assert_called_once_with("repos/Farama-Foundation/Minari", 12, "contributor")
                    self.assertIn("skipped", result)
                    self.assertIn("::warning::Minari#12", log.call_args.args[0])
                else:
                    with self.assertRaises(subprocess.CalledProcessError):
                        job.refresh("Minari", 12, True)
                    remind.assert_not_called()
                self.assertEqual(output.call_args.kwargs["stderr"], subprocess.PIPE)

    @patch("refresh_prs.api")
    def test_reminder_once_across_pages(self, api):
        root = "repos/Farama-Foundation/Minari"
        path = f"{root}/issues/12/comments"
        bot = {"login": "farama-pr-refresh[bot]"}
        first = [{"user": {"login": "someone"}, "body": job.REMINDER},
                 {"user": bot, "body": "Other reminder"}] * 50
        api.side_effect = [first, [], {}]
        job.remind_contributor(root, 12, "contributor")
        body = api.call_args.kwargs["comment"]
        self.assertIn("@contributor", body)
        self.assertIn(job.REMINDER, body)
        reads = [call(f"{path}?per_page=100&page={page}") for page in (1, 2)]
        self.assertEqual(api.call_args_list, reads + [call(path, comment=body)])

        api.reset_mock()
        api.side_effect = [first, [{"user": bot, "body": body}]]
        job.remind_contributor(root, 12, "contributor")
        self.assertEqual(api.call_args_list, reads)
