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

    def test_country_mention_in_general_question_does_not_select_countries(self):
        self.assertEqual(select_tool_servers("Explain the history of Japan"), set())

    def test_country_lookup_and_repo_traceability_can_coexist(self):
        self.assertEqual(select_tool_servers("Check the country API implementation against the documented requirements and tell me the capital of Japan"), {"countries", "repository"})

    def test_calculator_and_repository_can_coexist(self):
        self.assertEqual(select_tool_servers("Compare the documented formula with the code and calculate 12 * 5"), {"calculator", "repository"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
