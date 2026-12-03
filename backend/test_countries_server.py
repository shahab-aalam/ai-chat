import unittest
from unittest.mock import patch

from test_support import install_mcp_import_stub
install_mcp_import_stub()
from app.mcp_servers import countries_server


class CountriesServerConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_api_key_returns_configuration_error_without_request(self):
        with patch.object(countries_server, "API_KEY", ""):
            result = await countries_server.country_information("Japan")
        self.assertIn("REST_COUNTRIES_API_KEY is not configured", result["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
