"""Quick ground-truth check: run the same tools the chat agent uses, directly.
Usage: edit QUERY below, then run:
    python verify.py
"""
import json

from tools.well_search import search_well_data, search_knowledge
from tools.weather import get_weather
from tools.calculator import calculate

QUERY = "How many Section Mill rows are marked Remove Cement = Yes in this well report?"

print("=== search_well_data ===")
print(json.dumps(search_well_data(QUERY), indent=2, ensure_ascii=False)[:3000])

print("\n=== search_knowledge ===")
print(json.dumps(search_knowledge(QUERY, max_results=8), indent=2, ensure_ascii=False)[:3000])

# Uncomment to check a weather or calculator claim instead:
# print(get_weather("Islamabad"))
# print(calculate(2400, 0.15, "multiply"))
