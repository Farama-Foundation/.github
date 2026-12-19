import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import environment_version as scan


def review(old, new, pattern=""):
    files = {"base": old, "head": new}
    changed = [p for p in set(old) | set(new) if old.get(p) != new.get(p)]
    with (
        patch.object(scan, "names", lambda r: set(files[r])),
        patch.object(
            scan, "git", lambda *args: b"\0".join(p.encode() for p in changed)
        ),
        patch.object(scan, "content", lambda r, p: files[r][p].encode()),
    ):
        return scan.needs_review("base", "head", pattern)


class VersionTests(unittest.TestCase):
    def test_implementation(self):
        env = "gymnasium/envs/classic_control/cartpole.py"
        old = {env: "class CartPoleEnv:\n def step(self, x): return 1"}
        new = {env: "class CartPoleEnv:\n def step(self, x): return 2"}
        self.assertTrue(review(old, new))
        reg = "gymnasium/envs/__init__.py"
        old[reg] = 'register(id="CartPole-v1")'
        new[reg] = 'register(id="CartPole-v2")'
        self.assertFalse(review(old, new))
        new["pendulum.py"] = "class PendulumEnv: pass"
        self.assertTrue(review(old, new))
        del new["pendulum.py"]
        new[reg] = old[reg] + '\nregister(id="Pendulum-v2")'
        self.assertTrue(review(old, new))

    def test_nested_registration(self):
        old = {
            "__init__.py": 'def setup(): register(id="MiniGrid-Empty-5x5-v0", entry_point="minigrid.envs:EmptyEnv")'
        }
        new = {
            "__init__.py": old["__init__.py"].replace("v0", "v1"),
            "empty.py": "class EmptyEnv: pass",
        }
        self.assertFalse(review(old, new))

    def test_public_modules(self):
        old = {
            "classic/chess/chess.py": "reward = 0",
            "classic/chess_v6.py": "from chess import env",
        }
        new = {
            "classic/chess/chess.py": "reward = 1",
            "classic/chess_v7.py": "from chess import env",
        }
        self.assertFalse(review(old, new))
        new["classic/go/go.py"] = "reward = 2"
        self.assertTrue(review(old, new))

    def test_wrapper(self):
        a = {"wrappers.py": "class ScaleV1: factor = 1"}
        self.assertTrue(review(a, {"wrappers.py": "class ScaleV1: factor = 2"}))
        self.assertFalse(review(a, {"wrappers.py": "class ScaleV2: factor = 2"}))
        self.assertTrue(
            review(
                a, {"wrappers.py": "class ScaleV1: factor = 2\n__version__ = '2.0.0'"}
            )
        )

    def test_non_behavioral(self):
        old = {"e.py": "def step(x): return x"}
        new = {
            "e.py": 'def step(x: int) -> int:\n """Docs"""\n return x  # unchanged',
            "docs/a.py": "example()",
            "a/test_e.py": "assert False",
            "e.md": "docs",
        }
        self.assertFalse(review(old, new))
        self.assertFalse(review({}, {"unrelated.py": "reward=5"}, "envs/"))

    def test_native_and_assets(self):
        self.assertFalse(
            review({"a.cpp": "return 1;"}, {"a.cpp": "return 1; // comment"})
        )
        self.assertTrue(review({"a.cpp": "return 1;"}, {"a.cpp": "return 2;"}))
        self.assertTrue(review({}, {"assets/ant.xml": "<model/>"}))
        self.assertFalse(review({"data.json": '{"x":1}'}, {"data.json": '{"x": 1}'}))

    def test_comment(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY="org/project", GH_TOKEN="mock"):
            import environment_comment as comments
        pr = {
            "state": "open",
            "head": {"sha": "head"},
            "user": {"type": "User"},
            "labels": [],
            "draft": False,
        }
        records = [{"id": 1, "user": {"login": "other"}, "body": comments.marker}]
        labels = []

        def api(path, method="GET", data=None):
            if path == "/pulls/1":
                return pr
            if path.startswith("/labels/") and not labels:
                raise HTTPError(path, 404, "", {}, None)
            if path == "/labels":
                labels.append(data["name"])
            elif method == "POST":
                records.append(
                    {
                        "id": 2,
                        "user": {"login": "github-actions[bot]"},
                        "body": data["body"],
                    }
                )
            elif method == "DELETE":
                self.assertEqual(path, "/issues/comments/2")
                records.pop()
            return records

        with patch.object(comments, "api", api):
            for sha in ["head", "head", "head"]:
                comments.reconcile(1, sha, True)
            self.assertEqual(len(records), 2)
            self.assertEqual(labels, [comments.label])
            comments.reconcile(1, "stale", False)
            self.assertEqual(len(records), 2)
            comments.reconcile(1, "head", False)
            self.assertEqual(len(records), 1)
            comments.reconcile(1, "head", True)
            pr["labels"] = [{"name": comments.label}]
            comments.reconcile(1, "head", True)
            self.assertEqual(len(records), 1)
            pr.update(labels=[], draft=True)
            comments.reconcile(1, "head", True)
            self.assertEqual(len(records), 1)
