"""Build validated, format-neutral JSON from an uploaded well document."""

import hashlib
import json
from pathlib import Path

from .document_cache import load_parsed_document, save_parsed_document
from .document_loader import load_document_bytes
from .settings import DOCUMENTS_DIR, EXTRACTED_DATA_DIR
from .structured_store import get_active_document
from .well_parser import parse_well_document

INLINE_JSON_LIMIT = 24_000


def extract_uploaded_well_data(source_document=None, *, documents_dir=DOCUMENTS_DIR,
                               exports_dir=EXTRACTED_DATA_DIR / "exports"):
    """Extract the active or explicitly selected upload into dynamic JSON."""
    documents_dir = Path(documents_dir).resolve()
    selected_name = source_document or get_active_document()
    if not selected_name:
        raise ValueError("Upload a PDF or DOCX report before requesting extraction.")
    safe_name = Path(selected_name).name
    path = (documents_dir / safe_name).resolve()
    if path.parent != documents_dir:
        raise ValueError("The selected document must be inside the upload folder.")

    content = path.read_bytes()
    content_hash = hashlib.sha256(content).hexdigest()
    document = load_parsed_document(
        content_hash,
        source_name=path.name,
        source_path=str(path),
    )
    if document is None:
        document = load_document_bytes(content, path.name, str(path))
        save_parsed_document(document)
    parsed = parse_well_document(document)
    records_by_table = {}
    for record in parsed["records"]:
        key = (record.get("page_number"), record.get("table_index"))
        records_by_table.setdefault(key, []).append(record)

    sections = []
    sections_by_name = {}
    warnings = []

    def section_for(name):
        """Return a document section, creating its entry in encounter order."""
        name = name or "Unclassified"
        if name not in sections_by_name:
            entry = {"name": name, "content": []}
            sections_by_name[name] = entry
            sections.append(entry)
        return sections_by_name[name]

    for block in document.blocks:
        section_name = block.section or "Unclassified"
        if block.warning and block.extraction_method != "image_ocr":
            warnings.append({
                "message": block.warning,
                "page_number": block.page_number,
                "section": section_name,
            })
        if block.extraction_method == "ocr" and block.text.strip():
            warnings.append({
                "message": "OCR text was extracted; verify characters and technical labels against the source.",
                "page_number": block.page_number,
                "section": section_name,
            })
        if block.extraction_method == "image_ocr":
            warnings.append({
                "message": (
                    "Image labels were OCR-extracted; verify them against the source. "
                    "Schematic geometry and connections are not interpreted."
                    if not block.warning else f"Embedded image text could not be extracted: {block.warning}"
                ),
                "page_number": block.page_number,
                "section": section_name,
            })
        if block.block_type == "heading":
            section_name = block.text.strip().rstrip(":") or section_name
            section_for(section_name)
            continue

        section = section_for(section_name)
        if block.block_type == "table":
            table_records = records_by_table.pop(
                (block.page_number, block.table_index), []
            )
            if not table_records:
                table = {
                    "type": "table",
                    "columns": block.headers,
                    "rows": [
                        {"values": dict(zip(block.headers, row)), "needs_review": block.needs_review}
                        for row in block.rows
                    ],
                    "source": {
                        "page_number": block.page_number,
                        "table_index": block.table_index,
                    },
                    "needs_review": block.needs_review,
                }
                section["content"].append(table)
            for record in table_records:
                source = {
                    "page_number": record.get("page_number"),
                    "table_index": record.get("table_index"),
                }
                table = next((
                    item for item in reversed(section["content"])
                    if item.get("type") == "table" and item.get("source") == source
                ), None)
                if table is None:
                    table = {
                        "type": "table",
                        "columns": list(record.get("raw_values", {})),
                        "rows": [],
                        "source": source,
                        "needs_review": False,
                    }
                    section["content"].append(table)
                table["rows"].append({
                    "values": record.get("raw_values", {}),
                    "normalized": record.get("data", {}),
                    "source": {
                        "row_number": record.get("record_number"),
                        "record_name": record.get("record_name"),
                    },
                    "needs_review": record.get("needs_review", False),
                    "review_reason": record.get("review_reason"),
                })
                table["needs_review"] = table["needs_review"] or record.get("needs_review", False)
                if record.get("needs_review"):
                    warnings.append({
                        "message": record.get("review_reason") or "Table row needs review.",
                        "page_number": record.get("page_number"),
                        "section": section_name,
                        "record_number": record.get("record_number"),
                    })
            continue

        if block.text.strip():
            text_block = section["content"][-1] if (
                section["content"]
                and section["content"][-1].get("type") == "text"
                and section["content"][-1].get("source", {}).get("page_number") == block.page_number
            ) else None
            if text_block:
                text_block["text"] += "\n" + block.text
            else:
                section["content"].append({
                    "type": "text",
                    "text": block.text,
                    "source": {"page_number": block.page_number},
                })

    sections = [section for section in sections if section["content"]]
    result = {
        "document": {
            "name": document.source_name,
            "id": document.sha256,
            "type": document.file_type,
        },
        "sections": sections,
        "warnings": warnings,
    }
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    validated = json.loads(encoded)
    if len(validated["sections"]) != len(sections):
        raise ValueError("The extracted JSON did not preserve every discovered section.")
    included_rows = sum(
        1
        for section in sections
        for item in section["content"]
        if item.get("type") == "table"
        for row in item["rows"]
        if "normalized" in row
    )
    if included_rows != len(parsed["records"]):
        raise ValueError("The extracted JSON did not preserve every parsed table row.")

    output = {
        "document_name": document.source_name,
        "document_id": document.sha256,
        "section_count": len(sections),
        "table_count": sum(
            item.get("type") == "table"
            for section in sections for item in section["content"]
        ),
        "row_count": sum(
            len(item["rows"])
            for section in sections for item in section["content"]
            if item.get("type") == "table"
        ),
        "text_block_count": sum(
            item.get("type") == "text"
            for section in sections for item in section["content"]
        ),
        "warnings": warnings,
        "found": True,
    }
    if len(encoded) <= INLINE_JSON_LIMIT:
        output["extracted_json"] = encoded
        return output

    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    artifact_name = f"{hashlib.sha256(encoded.encode('utf-8')).hexdigest()}.json"
    artifact_path = exports_dir / artifact_name
    artifact_path.write_text(encoded, encoding="utf-8")
    output.update({
        "download_filename": f"{Path(document.source_name).stem}-well-data.json",
        "download_content": encoded,
        "saved_artifact": str(artifact_path),
    })
    return output
