import os
import subprocess
import tempfile
import unittest
from test_support import install_mcp_import_stub
install_mcp_import_stub()
from pathlib import Path

from app.mcp_servers import repository_server as repo


def git(cwd: Path, *args: str):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class RepositoryServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original_root = os.environ.get("GIT_REPOSITORY_ROOT")
        os.environ["GIT_REPOSITORY_ROOT"] = str(self.root)
        git(self.root, "init", "-b", "main")
        git(self.root, "config", "user.email", "test@example.invalid")
        git(self.root, "config", "user.name", "Repository MCP Test")
        (self.root / "auth.py").write_text(
            "ACCESS_TOKEN_TTL = 1800\ndef hash_password(value):\n    return value\n", encoding="utf-8"
        )
        git(self.root, "add", "auth.py")
        git(self.root, "commit", "-m", "Add initial authentication implementation")
        git(self.root, "checkout", "-b", "feature/refresh-token")
        with (self.root / "auth.py").open("a", encoding="utf-8") as handle:
            handle.write("\ndef refresh_token(token):\n    return token\n")
        git(self.root, "add", "auth.py")
        git(self.root, "commit", "-m", "Add refresh token handler")

    def tearDown(self):
        if self.original_root is None:
            os.environ.pop("GIT_REPOSITORY_ROOT", None)
        else:
            os.environ["GIT_REPOSITORY_ROOT"] = self.original_root
        self.temp.cleanup()

    def test_status_reports_branch_and_commit(self):
        result = repo.get_repository_status()
        self.assertEqual(result["branch"], "feature/refresh-token")
        self.assertEqual(len(result["head"]), 7)
        self.assertFalse(result["has_changes"])

    def test_latest_commit_matches_git_log(self):
        expected = subprocess.run(
            ["git", "log", "-1", "--format=%H%x00%h%x00%aI%x00%an%x00%s"],
            cwd=self.root, check=True, capture_output=True, text=True,
        ).stdout.strip().split("\0")

        result = repo.get_latest_commit()

        self.assertEqual(result["commit"], expected[0])
        self.assertEqual(result["short_commit"], expected[1])
        self.assertEqual(result["date"], expected[2])
        self.assertEqual(result["author"], expected[3])
        self.assertEqual(result["subject"], expected[4])

    def test_list_uncommitted_files_reports_staged_unstaged_and_untracked(self):
        (self.root / "auth.py").write_text("ACCESS_TOKEN_TTL = 3600\n", encoding="utf-8")
        (self.root / "staged.txt").write_text("staged\n", encoding="utf-8")
        git(self.root, "add", "staged.txt")
        (self.root / "new file.txt").write_text("untracked\n", encoding="utf-8")

        result = repo.list_uncommitted_files()

        self.assertEqual(result["count"], 3)
        files = {item["path"]: item for item in result["files"]}
        self.assertTrue(files["auth.py"]["unstaged"])
        self.assertTrue(files["staged.txt"]["staged"])
        self.assertTrue(files["new file.txt"]["untracked"])

    def test_list_uncommitted_files_empty_when_worktree_clean(self):
        result = repo.list_uncommitted_files()
        self.assertEqual(result, {
            "repository": str(self.root.resolve()), "files": [], "count": 0
        })

    def test_search_code_returns_file_and_line(self):
        result = repo.search_code("ACCESS_TOKEN_TTL")
        self.assertEqual(result["matches"][0]["file"], "auth.py")
        self.assertEqual(result["matches"][0]["line"], 1)

    def test_search_code_empty_result_is_not_an_error(self):
        result = repo.search_code("this_symbol_does_not_exist")
        self.assertEqual(result["matches"], [])
        self.assertNotIn("error", result)

    def test_read_file_returns_numbered_lines(self):
        result = repo.read_repository_file("auth.py", start_line=1, max_lines=2)
        self.assertIn("1: ACCESS_TOKEN_TTL = 1800", result["content"])
        self.assertTrue(result["truncated"])

    def test_path_traversal_is_rejected(self):
        result = repo.read_repository_file("../outside.txt")
        self.assertIn("error", result)
        self.assertIn("inside", result["error"])

    def test_file_history_returns_commits(self):
        result = repo.get_file_history("auth.py", limit=5)
        self.assertEqual(len(result["commits"]), 2)
        self.assertIn("Add refresh token handler", result["commits"][0]["subject"])

    def test_branch_comparison_returns_changed_file(self):
        result = repo.compare_branches("main", "feature/refresh-token")
        self.assertEqual(result["files"], [{"change": "M", "file": "auth.py"}])

    def test_invalid_branch_ref_is_rejected(self):
        result = repo.compare_branches("--help", "main")
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
