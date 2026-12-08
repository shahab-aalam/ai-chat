import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_support import install_mcp_import_stub
install_mcp_import_stub()

from app import database, pr_workflow
from app.mcp_servers import repository_server


def git(cwd: Path, *args: str) -> str:
    git_args = (["--git-dir", str(cwd)] if (cwd / "HEAD").is_file() and (cwd / "objects").is_dir() else [])
    return subprocess.run(
        ["git", *git_args, *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class PullRequestWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.work = self.root / "work"
        self.origin = self.root / "origin.git"
        self.cache = self.root / "cache"
        self.work.mkdir()
        git(self.work, "init", "-b", "main")
        git(self.work, "config", "user.email", "test@example.invalid")
        git(self.work, "config", "user.name", "PR Workflow Test")
        lines = ["def calculate():", "    early = 1"] + [
            f"    context_{index} = {index}" for index in range(10)
        ] + ["    late = 1", "    return early + late"]
        (self.work / "service.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Create target implementation")
        git(self.work, "init", "--bare", str(self.origin))
        git(self.work, "remote", "add", "origin", str(self.origin))
        git(self.work, "push", "-u", "origin", "main")

        git(self.work, "checkout", "-b", "feature/selected-changes")
        (self.work / "service.py").write_text(
            "\n".join(["def calculate():", "    early = 2"] + [
                f"    context_{index} = {index}" for index in range(10)
            ] + ["    late = 2", "    return early + late"]) + "\n",
            encoding="utf-8",
        )
        (self.work / "unselected.py").write_text("UNSELECTED = True\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Change two calculations and add module")
        git(self.work, "push", "-u", "origin", "feature/selected-changes")

        self.previous_env = {
            key: os.environ.get(key)
            for key in ("GIT_REMOTE_URL", "GIT_CACHE_DIR", "GIT_ALLOW_LOCAL_REMOTE")
        }
        os.environ["GIT_REMOTE_URL"] = str(self.origin)
        os.environ["GIT_CACHE_DIR"] = str(self.cache)
        os.environ["GIT_ALLOW_LOCAL_REMOTE"] = "true"
        self.db_path = self.root / "workflow.db"
        self.db_patch = patch.object(database, "SQLITE_PATH", self.db_path)
        self.db_patch.start()
        database.init_db()
        database.create_session("session-pr")
        comparison = repository_server.compare_remote_branches(
            "feature/selected-changes", "main"
        )
        self.assertNotIn("error", comparison)
        self.workflow = pr_workflow.new_workflow("session-pr", comparison)

    def tearDown(self):
        self.db_patch.stop()
        for key, value in self.previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def selection(self, **selection):
        return {"files": [], "hunks": {}, **selection}

    def test_preview_includes_only_selected_hunk_and_is_persisted_with_session(self):
        service_file = next(
            item for item in self.workflow["comparison"]["files"]
            if item["path"] == "service.py"
        )
        self.assertEqual(len(service_file["hunks"]), 2)
        payload = {
            "selection": self.selection(hunks={"service.py": [0]}),
            "title": "Update the early calculation",
            "body": "Include just the first change.",
            "draft": True,
        }

        preview = pr_workflow.preview_workflow(
            "session-pr", self.workflow["id"], payload
        )

        self.assertEqual(preview["status"], "preview_ready")
        self.assertEqual(preview["preview"]["files"], ["service.py"])
        self.assertEqual(preview["preview"]["additions"], 1)
        self.assertEqual(preview["preview"]["deletions"], 1)
        self.assertIn("early = 2", preview["preview"]["diff"])
        self.assertNotIn("late = 2", preview["preview"]["diff"])
        loaded = database.get_session("session-pr")["pull_request_workflows"][0]
        self.assertEqual(loaded["selection"], payload["selection"])
        self.assertEqual(loaded["preview"]["target_commit"], self.workflow["comparison"]["target_commit"])

    def test_preview_can_include_a_whole_added_file(self):
        payload = {
            "selection": self.selection(files=["unselected.py"]),
            "title": "Add the new module",
        }
        preview = pr_workflow.preview_workflow("session-pr", self.workflow["id"], payload)
        self.assertEqual(preview["preview"]["files"], ["unselected.py"])
        self.assertEqual(preview["preview"]["additions"], 1)
        self.assertIn("UNSELECTED = True", preview["preview"]["diff"])

    def test_invalid_or_empty_selection_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least one file"):
            pr_workflow.preview_workflow(
                "session-pr", self.workflow["id"],
                {"selection": {"files": [], "hunks": {}}, "title": "Nothing selected"},
            )
        with self.assertRaisesRegex(ValueError, "not in this branch comparison"):
            pr_workflow.preview_workflow(
                "session-pr", self.workflow["id"],
                {"selection": self.selection(files=["../../outside"]), "title": "Invalid"},
            )
        with self.assertRaisesRegex(ValueError, "invalid hunk"):
            pr_workflow.preview_workflow(
                "session-pr", self.workflow["id"],
                {"selection": self.selection(hunks={"service.py": [999]}), "title": "Invalid"},
            )

    def test_stale_branch_snapshot_requires_a_fresh_comparison(self):
        (self.work / "service.py").write_text("changed after review\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Move source branch after comparison")
        git(self.work, "push", "origin", "feature/selected-changes")

        with self.assertRaisesRegex(ValueError, "changed after comparison"):
            pr_workflow.preview_workflow(
                "session-pr", self.workflow["id"],
                {
                    "selection": self.selection(files=["unselected.py"]),
                    "title": "Add module",
                },
            )

    def test_confirmation_is_required_before_any_publication(self):
        with self.assertRaisesRegex(ValueError, "Explicit confirmation"):
            pr_workflow.create_pull_request(
                "session-pr", self.workflow["id"], confirmed=False
            )

    def test_branch_change_after_preview_blocks_publication(self):
        pr_workflow.preview_workflow(
            "session-pr",
            self.workflow["id"],
            {
                "selection": self.selection(files=["unselected.py"]),
                "title": "Add the new module",
            },
        )
        (self.work / "unselected.py").write_text("UNSELECTED = False\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Update source after user preview")
        git(self.work, "push", "origin", "feature/selected-changes")

        with patch.object(pr_workflow, "_github_slug", return_value="acme/demo"):
            with self.assertRaisesRegex(ValueError, "changed after comparison"):
                pr_workflow.create_pull_request(
                    "session-pr", self.workflow["id"], confirmed=True
                )
        self.assertEqual(
            database.get_pr_workflow("session-pr", self.workflow["id"])["status"],
            "failed",
        )
        self.assertNotIn(
            "ai-chat/pr-",
            git(self.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/ai-chat"),
        )

    def test_confirmed_publish_pushes_only_selected_patch_and_opens_github_pr(self):
        pr_workflow.preview_workflow(
            "session-pr",
            self.workflow["id"],
            {
                "selection": self.selection(hunks={"service.py": [0]}),
                "title": "Update the early calculation",
                "body": "Only the selected hunk is included.",
                "draft": True,
            },
        )
        gh_commands = []
        with patch.object(pr_workflow, "_github_slug", return_value="acme/demo"):
            def fake_runner(command, **kwargs):
                if command[0] == "gh":
                    gh_commands.append(command)
                    return subprocess.CompletedProcess(
                        command, 0,
                        stdout="https://github.com/acme/demo/pull/42\n",
                        stderr="",
                    )
                return subprocess.run(command, **kwargs)

            created = pr_workflow.create_pull_request(
                "session-pr", self.workflow["id"], confirmed=True, runner=fake_runner
            )

        self.assertEqual(created["status"], "created")
        self.assertEqual(created["pr_url"], "https://github.com/acme/demo/pull/42")
        self.assertEqual(created["preview"]["files"], ["service.py"])
        self.assertIn("--base", gh_commands[0])
        self.assertEqual(gh_commands[0][gh_commands[0].index("--base") + 1], "main")
        self.assertIn("--draft", gh_commands[0])
        self.assertEqual(gh_commands[0][gh_commands[0].index("--title") + 1], "Update the early calculation")
        self.assertEqual(gh_commands[0][gh_commands[0].index("--body") + 1], "Only the selected hunk is included.")
        branch_ref = f"refs/heads/{created['head_branch']}"
        published_text = git(self.origin, "show", f"{branch_ref}:service.py")
        self.assertIn("early = 2", published_text)
        self.assertIn("late = 1", published_text)
        self.assertNotIn("unselected.py", git(self.origin, "ls-tree", "-r", "--name-only", branch_ref))
        self.assertEqual(git(self.origin, "rev-parse", "refs/heads/main"), self.workflow["comparison"]["target_commit"])
        self.assertEqual(database.get_pr_workflow("session-pr", self.workflow["id"])["pr_url"], created["pr_url"])

    def test_cancelled_workflow_is_persisted_and_does_not_publish(self):
        cancelled = pr_workflow.cancel_workflow("session-pr", self.workflow["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(
            database.get_session("session-pr")["pull_request_workflows"][0]["status"],
            "cancelled",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
