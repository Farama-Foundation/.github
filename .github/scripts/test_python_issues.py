import datetime as dt
import unittest
from unittest.mock import patch

import python_issues as py


class LifecycleTests(unittest.TestCase):
    def test_feed(self):
        rows = {
            "3.15": dict(status="bugfix", first_release="2026-10-09"),
            "3.16": dict(status="feature", first_release="2027-10-06"),
            "3.11": dict(status="security", end_of_life="2027-10"),
            "3.10": dict(status="end-of-life", end_of_life="2026-10-01"),
        }
        today = dt.date(2027, 10, 7)
        self.assertEqual(list(py.milestones(rows, today)), [])
        rows["3.16"]["status"] = "bugfix"
        rows["3.11"].update(status="end-of-life", end_of_life="2027-10-07")
        self.assertEqual(list(py.milestones(rows, today)), [
            ("3.16", "first_release", dt.date(2027, 10, 6)),
            ("3.11", "end_of_life", today),
        ])

    @patch("python_issues.api")
    def test_retry(self, api):
        issues = []
        args = ("Example", issues, "example[bot]", True, "3.16", "first_release", dt.date(2027, 10, 6))
        py.track(*args[:3], False, *args[4:])
        api.assert_not_called()
        issue = dict(number=1, node_id="id", html_url="example", state="open",
                     user={"login": "example[bot]"})
        api.side_effect = [issue, [], RuntimeError("full")]
        with self.assertRaises(RuntimeError):
            py.track(*args)
        issue.update(api.call_args_list[0].kwargs)
        issues.append(issue)
        api.reset_mock()
        api.side_effect = [[], {"data": {"pinIssue": {"issue": {"id": "id"}}}}]
        py.track(*args)
        self.assertEqual(api.call_count, 2)
        self.assertEqual(api.call_args.args[0], "graphql")
        for event in ["pinned", "unpinned"]:
            api.reset_mock()
            api.side_effect = [[{"event": event}]]
            py.track(*args)
            self.assertEqual(api.call_count, 1)
        api.reset_mock()
        issue["state"] = "closed"
        py.track(*args)
        api.assert_not_called()
