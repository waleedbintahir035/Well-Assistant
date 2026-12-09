import json
import tempfile
import unittest
from pathlib import Path

import schematic
from rag.structured_store import connect, initialize


def _row(connection, section, page, data):
    connection.execute(
        "INSERT INTO well_records (source_path, source_name, page_number, section, record_name, record_json, source_text, needs_review) "
        "VALUES ('/x/r.pdf', 'r.pdf', ?, ?, '', ?, '', 0)",
        (page, section, json.dumps({"data": data})),
    )


class SchematicTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "s.db"
        with connect(self.db) as connection:
            initialize(connection)
            connection.execute("INSERT INTO documents (source_path, source_name, sha256, file_type, present_sections, missing_sections) "
                               "VALUES ('/x/r.pdf', 'r.pdf', 'h', 'pdf', '[]', '[]')")
            _row(connection, "Hole Casing Data", 2, {"string_type": "Surface Casing", "string_size_in": 24, "hole_size_in": 28,
                                                      "md_top_ft": 30, "md_base_ft": "1,000", "toc_ft": 500})
            _row(connection, "Perforation", 4, {"md_top_ft": 3326, "md_base_ft": 3346, "shot_type": "SINGLE"})
            _row(connection, "Perforation", 4, {"md_top_ft": 5000, "md_base_ft": 4000, "shot_type": "SINGLE"})  # impossible
            _row(connection, "Solid Plug", 4, {"plug_type": "Bismuth Plug", "md_top_ft": 4269, "md_base_ft": 4609})
            _row(connection, "Section Mill", 3, {"string_type": "Liner", "md_top_ft": "-", "md_base_ft": "-"})  # no depths
            _row(connection, "Wellhead", 2, {"type": "UNIHEAD", "slots": 4})

    def test_collects_items_with_pages_and_numbers(self):
        result = schematic.build_schematic("r.pdf", self.db)
        self.assertEqual(result["casings"][0]["base"], 1000.0)  # "1,000" read as a number
        self.assertEqual(result["casings"][0]["page"], 2)
        self.assertEqual(result["casings"][0]["size"], 24.0)
        self.assertEqual(result["plugs"][0]["kind"], "Solid Plug")
        self.assertEqual(result["wellhead"]["type"], "UNIHEAD")
        self.assertEqual(result["max_depth"], 5000.0)
        self.assertFalse(result["empty"])

    def test_flags_impossible_depths_and_skips_items_without_depths(self):
        result = schematic.build_schematic("r.pdf", self.db)
        self.assertEqual(result["perforations"][1]["flags"], ["Base is shallower than the top"])
        self.assertEqual(result["perforations"][0]["flags"], [])
        self.assertEqual(result["cuts"], [])
        self.assertTrue(any("no usable depths" in warning for warning in result["warnings"]))

    def test_report_without_hardware_is_empty(self):
        self.assertTrue(schematic.build_schematic("missing.pdf", self.db)["empty"])


class SchematicEndpointTests(unittest.TestCase):
    def test_unknown_report_is_404(self):
        from fastapi.testclient import TestClient
        from server import app

        self.assertEqual(TestClient(app).get("/api/documents/nope.pdf/schematic").status_code, 404)


if __name__ == "__main__":
    unittest.main()
