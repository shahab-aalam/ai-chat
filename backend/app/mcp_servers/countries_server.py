import os
import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("countries")
API_URL = os.getenv("REST_COUNTRIES_API_URL", "https://api.restcountries.com/countries/v5")
API_KEY = os.getenv("REST_COUNTRIES_API_KEY", "")

@mcp.tool()
async def country_information(country: str) -> dict:
    """Look up a country by name or ISO alpha-2/alpha-3 code using REST Countries API v5."""
    if not API_KEY:
        return {"error": "REST_COUNTRIES_API_KEY is not configured in backend/.env."}
    headers = {"Authorization": f"Bearer {API_KEY}"}
    params = {
        "q": country,
        "limit": 10,
        "response_fields": "names.common,names.official,codes.alpha_2,codes.alpha_3,capitals,region,subregion,population,flag.emoji"
    }
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(API_URL, headers=headers, params=params)
        response.raise_for_status()
        payload = response.json()

    objects = payload.get("data", {}).get("objects", [])
    if not objects:
        return {"error": f"No country found for '{country}'."}

    needle = country.strip().casefold()
    def get_value(obj, *keys):
        value = obj
        for key in keys:
            value = value.get(key, {}) if isinstance(value, dict) else {}
        return value if value != {} else None

    selected = None
    for item in objects:
        candidates = [
            get_value(item, "names", "common"),
            get_value(item, "names", "official"),
            get_value(item, "codes", "alpha_2"),
            get_value(item, "codes", "alpha_3"),
        ]
        if any(str(v).casefold() == needle for v in candidates if v):
            selected = item
            break
    selected = selected or objects[0]
    return {
        "name": get_value(selected, "names", "common"),
        "official_name": get_value(selected, "names", "official"),
        "alpha_2": get_value(selected, "codes", "alpha_2"),
        "alpha_3": get_value(selected, "codes", "alpha_3"),
        "capital": selected.get("capitals"),
        "region": selected.get("region"),
        "subregion": selected.get("subregion"),
        "population": selected.get("population"),
        "flag": get_value(selected, "flag", "emoji"),
    }

if __name__ == "__main__":
    mcp.run(transport="stdio")
