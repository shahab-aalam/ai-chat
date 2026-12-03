import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_support import install_mcp_import_stub
install_mcp_import_stub()
from app.mcp_servers import repository_server as repo


def git(cwd: Path, *args: str):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class RemoteRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.work = self.root / "work"
        self.origin = self.root / "origin.git"
        self.cache = self.root / "cache"
        self.work.mkdir()
        git(self.work, "init", "-b", "main")
        git(self.work, "config", "user.email", "test@example.invalid")
        git(self.work, "config", "user.name", "Remote MCP Test")
        (self.work / "service.py").write_text(
            "def calculate(value):\n    return value + 1\n", encoding="utf-8"
        )
        (self.work / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nbase-image")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Initial main implementation")
        git(self.work, "init", "--bare", str(self.origin))
        git(self.work, "remote", "add", "origin", str(self.origin))
        git(self.work, "push", "-u", "origin", "main")
        git(self.work, "checkout", "-b", "feature/calculation")
        (self.work / "service.py").write_text(
            "def calculate(value, multiplier=2):\n    result = value * multiplier\n    return result + 1\n", encoding="utf-8"
        )
        (self.work / "new_module.py").write_text("FEATURE_ENABLED = True\n", encoding="utf-8")
        (self.work / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfeature-image-updated")
        git(self.work, "add", ".")
        git(self.work, "commit", "-m", "Update calculation and add module")
        git(self.work, "push", "-u", "origin", "feature/calculation")

        self.previous = {key: os.environ.get(key) for key in (
            "GIT_REMOTE_URL", "GIT_CACHE_DIR", "GIT_ALLOW_LOCAL_REMOTE"
        )}
        os.environ["GIT_REMOTE_URL"] = str(self.origin)
        os.environ["GIT_CACHE_DIR"] = str(self.cache)
        os.environ["GIT_ALLOW_LOCAL_REMOTE"] = "true"

    def tearDown(self):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def test_remote_branch_listing_does_not_clone_repository(self):
        result = repo.list_remote_branches()
        self.assertNotIn("error", result)
        self.assertIn("main", result["branches"])
        self.assertIn("feature/calculation", result["branches"])
        self.assertFalse((self.cache / "github-remote.git").exists())

    def test_fetch_remote_repository_clones_and_lists_branches(self):
        result = repo.fetch_remote_repository()
        self.assertNotIn("error", result)
        self.assertIn("main", result["branches"])
        self.assertIn("feature/calculation", result["branches"])
        self.assertTrue((self.cache / "github-remote.git" / "HEAD").exists())

    def test_existing_non_repository_cache_path_returns_actionable_error(self):
        cache_repo = self.cache / "github-remote.git"
        cache_repo.mkdir(parents=True)
        marker = cache_repo / "keep.txt"
        marker.write_text("preserve existing contents", encoding="utf-8")

        result = repo.fetch_remote_repository()

        self.assertIn("error", result)
        self.assertIn("Move the existing folder", result["error"])
        self.assertEqual(marker.read_text(encoding="utf-8"), "preserve existing contents")

    def test_empty_interrupted_clone_scaffold_is_recovered(self):
        cache_repo = self.cache / "github-remote.git"
        for relative in (
            "hooks", "info", "objects", "objects/info", "objects/pack",
            "refs", "refs/heads", "refs/remotes", "refs/remotes/origin", "refs/tags",
        ):
            (cache_repo / relative).mkdir(parents=True, exist_ok=True)

        result = repo.fetch_remote_repository()

        self.assertNotIn("error", result)
        self.assertIn("main", result["branches"])
        self.assertTrue((cache_repo / "HEAD").exists())

    def test_remote_comparison_returns_full_diff_and_line_numbers(self):
        result = repo.compare_remote_branches("feature/calculation", "main")
        self.assertNotIn("error", result)
        self.assertEqual(result["source_branch"], "feature/calculation")
        self.assertEqual(result["target_branch"], "main")
        self.assertEqual(result["changed_file_count"], 3)
        self.assertEqual(result["source_only_commit_count"], 1)
        files = {item["path"]: item for item in result["files"]}
        code = files["service.py"]
        self.assertFalse(code["binary"])
        self.assertIn("def calculate(value, multiplier=2):", code["diff"])
        self.assertTrue(any(line["type"] == "added" and line["new_line"] == 1
                            for hunk in code["hunks"] for line in hunk["lines"]))
        self.assertTrue(any(line["type"] == "removed" and line["old_line"] == 1
                            for hunk in code["hunks"] for line in hunk["lines"]))
        self.assertEqual(code["target"]["line_count"], 2)
        self.assertEqual(code["source"]["line_count"], 3)
        self.assertTrue(files["diagram.png"]["binary"])
        self.assertIsNone(files["diagram.png"]["diff"])
        self.assertEqual(files["new_module.py"]["change_type"], "added")
        self.assertTrue(result["complete"])

    def test_comparison_fetches_only_requested_branches(self):
        git(self.work, "checkout", "-b", "unrelated")
        (self.work / "unrelated.txt").write_text("not part of this comparison\n", encoding="utf-8")
        git(self.work, "add", "unrelated.txt")
        git(self.work, "commit", "-m", "Add unrelated branch")
        git(self.work, "push", "-u", "origin", "unrelated")

        result = repo.compare_remote_branches("main", "feature/calculation")

        self.assertNotIn("error", result)
        fetched = repo._run_git_at(
            self.cache / "github-remote.git",
            "for-each-ref", "--format=%(refname:strip=3)", "refs/remotes/origin",
        )
        self.assertEqual(set(fetched.splitlines()), {"main", "feature/calculation"})

    def test_main_as_source_marks_main_only_lines_as_additions(self):
        result = repo.compare_remote_branches("main", "feature/calculation")

        self.assertNotIn("error", result)
        service = next(item for item in result["files"] if item["path"] == "service.py")
        added_lines = [
            line for hunk in service["hunks"] for line in hunk["lines"]
            if line["type"] == "added"
        ]
        self.assertTrue(any(line["text"] == "def calculate(value):" for line in added_lines))

    def test_invalid_remote_url_rejected_without_network_access(self):
        os.environ["GIT_REMOTE_URL"] = "https://example.com/owner/repo.git"
        with self.assertRaises(ValueError):
            repo._remote_url()

    def test_branch_name_option_injection_rejected(self):
        with self.assertRaises(ValueError):
            repo._validate_ref("--upload-pack=evil", "branch")

    def test_hunk_parser_tracks_old_and_new_line_numbers(self):
        patch = """@@ -4,2 +4,3 @@ def sample
 keep = True
-old = 1
+new = 1
+extra = 2
"""
        hunks = repo._parse_hunks(patch)
        lines = hunks[0]["lines"]
        self.assertEqual(lines[0]["old_line"], 4)
        self.assertEqual(lines[0]["new_line"], 4)
        self.assertEqual(lines[1]["old_line"], 5)
        self.assertIsNone(lines[1]["new_line"])
        self.assertEqual(lines[2]["new_line"], 5)
        self.assertEqual(lines[3]["new_line"], 6)

    def test_oversized_text_file_is_explicitly_marked_truncated(self):
        (self.work / "large.txt").write_text("x" * (repo.MAX_FILE_BYTES + 1), encoding="utf-8")
        git(self.work, "add", "large.txt")
        git(self.work, "commit", "-m", "Add large file")
        git(self.work, "push", "origin", "feature/calculation")
        result = repo.compare_remote_branches("feature/calculation", "main")
        large = next(item for item in result["files"] if item["path"] == "large.txt")
        self.assertTrue(large["diff_truncated"])
        self.assertIsNone(large["diff"])
        self.assertFalse(result["complete"])



if __name__ == "__main__":
    unittest.main(verbosity=2)
