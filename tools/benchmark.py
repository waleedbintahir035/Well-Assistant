"""Measure how long questions take with the index versus without it.

    python -m tools.benchmark                 # every indexed report, 5 runs each
    python -m tools.benchmark --report "X.pdf" --runs 10

For each report it times (median of the runs, in milliseconds):
  * baseline      read every page of the PDF and scan for the words (what you do with no index)
  * table query   the structured lookup behind exact questions ("perforations", "casing"...)
  * passage search the semantic search (skipped if no embedding model is available)

Nothing is sent anywhere and nothing is written. Numbers depend on the machine and the report, so quote
them with the report's page count and the date.
"""

import argparse
import statistics
import time
from pathlib import Path

TABLE_QUERIES = ["perforations", "casing", "how many perforation rows"]
PASSAGE_QUERIES = ["what is the total depth", "which formation was perforated"]


def _median_ms(function, runs):
    times = []
    for _ in range(runs):
        started = time.perf_counter()
        function()
        times.append((time.perf_counter() - started) * 1000)
    return statistics.median(times)


def _baseline(path, words):
    from pypdf import PdfReader

    def scan():
        reader = PdfReader(str(path))
        for page in reader.pages:
            text = (page.extract_text() or "").lower()
            any(word in text for word in words)
    return scan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", help="only this indexed report")
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args(argv)

    from rag import settings, structured_store, well_data_search
    from rag.knowledge_search import search_knowledge

    documents = structured_store.list_documents()
    if args.report:
        documents = [d for d in documents if d["source_name"] == args.report]
    if not documents:
        print("No matching indexed reports. Index one first: well-reports index <file.pdf>")
        return 1

    print(f"{'report':40} {'pages':>5} {'baseline':>10} {'table query':>12} {'passage search':>15}")
    for document in documents:
        name = document["source_name"]
        path = Path(document.get("source_path") or Path(settings.DOCUMENTS_DIR) / name)
        pages = "?"
        baseline = "n/a"
        if path.suffix.lower() == ".pdf" and path.is_file():
            from pypdf import PdfReader
            pages = len(PdfReader(str(path)).pages)
            baseline = f"{_median_ms(_baseline(path, ['perforation', 'casing']), args.runs):.0f} ms"
        table = statistics.median(
            _median_ms(lambda q=q: well_data_search.search_structured_data(q, source_document=name), args.runs)
            for q in TABLE_QUERIES
        )
        try:
            search_knowledge(PASSAGE_QUERIES[0], source_document=name, ingest=False)  # warm-up (loads the models)
            passage = f"{statistics.median(_median_ms(lambda q=q: search_knowledge(q, source_document=name, ingest=False), args.runs) for q in PASSAGE_QUERIES):.0f} ms"
        except Exception as error:  # no embedding model available, etc.
            passage = f"skipped ({type(error).__name__})"
        print(f"{name[:40]:40} {pages!s:>5} {baseline:>10} {table:>9.0f} ms {passage:>15}")
    print("\nMedian of", args.runs, "runs. Passage search excludes the one-off model load.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
