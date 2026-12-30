import unittest
from app.tool_routing import select_tool_servers


class ToolRoutingTests(unittest.TestCase):
    def test_general_question_does_not_start_mcp(self):
        self.assertEqual(select_tool_servers("Explain MCP in simple words"), set())

    def test_calculation_selects_calculator(self):
        self.assertEqual(select_tool_servers("Calculate 125 multiplied by 8"), {"calculator"})

    def test_country_fact_selects_countries(self):
        self.assertEqual(select_tool_servers("What is the capital of Japan?"), {"countries"})

    def test_requirement_to_code_selects_repository_only(self):
        self.assertEqual(select_tool_servers("Does our implementation satisfy the uploaded authentication requirements?"), {"repository"})

    def test_compare_document_with_repository_selects_repository(self):
        self.assertEqual(select_tool_servers("Compare the uploaded document with the repository"), {"repository"})

    def test_api_documentation_against_code_selects_repository(self):
        self.assertEqual(select_tool_servers("Validate the API documentation against the source code"), {"repository"})

    def test_git_status_selects_repository(self):
        self.assertEqual(select_tool_servers("Show me the current git status"), {"repository"})

    def test_branch_and_latest_commit_question_selects_repository(self):
        self.assertEqual(
            select_tool_servers("What branch am I on, and what is the latest commit?"),
            {"repository"},
        )

    def test_last_commit_question_selects_repository(self):
        self.assertEqual(select_tool_servers("show the last commit"), {"repository"})

    def test_current_commit_question_selects_repository(self):
        self.assertEqual(select_tool_servers("what is the current commit"), {"repository"})

    def test_read_repository_file_selects_repository(self):
        self.assertEqual(
            select_tool_servers("Read the repository file backend/app/config.py"),
            {"repository"},
        )

    def test_read_file_path_selects_repository(self):
        self.assertEqual(select_tool_servers("Read backend/app/config.py"), {"repository"})

    def test_show_repo_file_selects_repository(self):
        self.assertEqual(
            select_tool_servers("Show me backend/app/config.py from the repo"),
            {"repository"},
        )

    def test_country_mention_in_general_question_does_not_select_countries(self):
        self.assertEqual(select_tool_servers("Explain the history of Japan"), set())

    def test_country_lookup_and_repo_traceability_can_coexist(self):
        self.assertEqual(select_tool_servers("Check the country API implementation against the documented requirements and tell me the capital of Japan"), {"countries", "repository"})

    def test_calculator_and_repository_can_coexist(self):
        self.assertEqual(select_tool_servers("Compare the documented formula with the code and calculate 12 * 5"), {"calculator", "repository"})

    def test_remote_git_branch_comparison_routes_to_repository(self):
        self.assertEqual(select_tool_servers("Compare remote GitLab branches feature/a and develop and show full code diff"), {"repository"})

    def test_remote_branch_listing_routes_to_gitlab_mcp(self):
        self.assertEqual(select_tool_servers("List all remote GitLab branches"), {"gitlab"})

    def test_gitlab_file_read_routes_to_gitlab_mcp(self):
        self.assertEqual(
            select_tool_servers("Read backend/app/config.py from the GitLab repository"),
            {"gitlab"},
        )

    def test_file_read_mentioning_gitlab_routes_to_gitlab_mcp(self):
        self.assertEqual(
            select_tool_servers("Read backend/app/agent.py from GitLab"),
            {"gitlab"},
        )

    def test_general_gitlab_question_does_not_start_mcp(self):
        self.assertEqual(select_tool_servers("What is GitLab?"), set())

    def test_remote_gitlab_branch_comparison_uses_repository_diff(self):
        self.assertEqual(
            select_tool_servers("Compare remote GitLab branches feature/a and develop"),
            {"repository"},
        )

    def test_local_branch_comparison_routes_to_repository(self):
        self.assertEqual(
            select_tool_servers("Compare local branches main and workbranch. List the changed files."),
            {"repository"},
        )

    def test_uncommitted_file_request_routes_to_repository(self):
        self.assertEqual(
            select_tool_servers("show the list of all uncommitted files"),
            {"repository"},
        )

    def test_branch_code_missing_from_target_routes_to_repository(self):
        self.assertEqual(select_tool_servers("Which code in branch feature/hydraulics does not yet exist in develop?"), {"repository"})



if __name__ == "__main__":
    unittest.main(verbosity=2)
