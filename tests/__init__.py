"""Point every test at a throwaway data directory before rag.settings is imported.

Several agent tests exercise real report search, which reads - and, for
stale reports, reindexes - the configured documents/, chroma_db/ and SQLite
paths. Without this, running the suite touched the real uploaded reports.
Run tests from the project root as a package (python -m unittest discover -t . -s tests)
so this module is imported first.
"""

import os

os.environ["LLM_PROVIDER"] = "ollama"  # tests never call the hosted model
os.environ["WELL_AUTH"] = "off"  # API tests run without an account; tests/test_accounts.py turns it on
os.environ["WELL_SKIP_WARMUP"] = "1"  # no background model loading during tests
os.environ["RATE_LIMIT"] = "off"  # test_webguard turns limits on for its own checks
import tempfile

_TEST_ROOT = tempfile.mkdtemp(prefix="well-report-tests-")
os.environ["WELL_DOCUMENTS_DIR"] = os.path.join(_TEST_ROOT, "documents")
os.environ["WELL_DATA_DIR"] = os.path.join(_TEST_ROOT, "extracted_data")
os.environ["WELL_CHROMA_DIR"] = os.path.join(_TEST_ROOT, "chroma_db")
os.makedirs(os.environ["WELL_DOCUMENTS_DIR"], exist_ok=True)
