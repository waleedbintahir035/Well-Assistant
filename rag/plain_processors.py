"""Extract searchable text and tables from plain-text and delimited files."""

import csv
import io
from pathlib import Path

from .errors import DocumentProcessingError
from .models import DocumentBlock


def extract_text_file(content, source_name, source_path):
    """Turn a UTF-8 text file into page-aware paragraph blocks."""
    text = _decode(content, source_name)
    blocks = []
    for page_number, page_text in enumerate(text.split("\f"), start=1):
        for paragraph in (part.strip() for part in page_text.splitlines()):
            if paragraph:
                blocks.append(DocumentBlock(
                    source_name, source_path, "paragraph", paragraph,
                    page_number=page_number,
                ))
    return blocks


def extract_csv_file(content, source_name, source_path):
    """Preserve a CSV header and its original row values as a searchable table."""
    text = _decode(content, source_name)
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as error:
        raise DocumentProcessingError(f"Could not parse '{source_name}': {error}") from error
    rows = [[cell.strip() for cell in row] for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        return []
    headers = rows[0]
    data_rows = rows[1:] if len(rows) > 1 else []
    rendered = "\n".join(
        " | ".join(f"{name}: {value}" for name, value in zip(headers, row))
        for row in data_rows
    )
    return [DocumentBlock(
        source_name, source_path, "table", rendered or " | ".join(headers),
        section=Path(source_name).stem, page_number=1, table_index=1,
        headers=headers, rows=data_rows,
    )]


def extract_xlsx_file(content, source_name, source_path):
    """Extract every worksheet as a named table while preserving cell text."""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise DocumentProcessingError("Install openpyxl to read XLSX files.") from error
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as error:
        raise DocumentProcessingError(f"Could not parse '{source_name}': {error}") from error
    blocks = []
    try:
        for sheet in workbook.worksheets:
            rows = [
                ["" if value is None else str(value).strip() for value in row]
                for row in sheet.iter_rows(values_only=True)
            ]
            rows = [row for row in rows if any(cell for cell in row)]
            if not rows:
                continue
            headers = rows[0]
            data_rows = rows[1:]
            rendered = "\n".join(
                " | ".join(f"{name}: {value}" for name, value in zip(headers, row))
                for row in data_rows
            )
            blocks.append(DocumentBlock(
                source_name, source_path, "table", rendered or " | ".join(headers),
                section=sheet.title, page_number=1, table_index=len(blocks) + 1,
                headers=headers, rows=data_rows,
            ))
    finally:
        workbook.close()
    return blocks


def _decode(content, source_name):
    """Decode text data using UTF-8 with a safe Windows-compatible fallback."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return content.decode("cp1252")
        except UnicodeDecodeError as error:
            raise DocumentProcessingError(f"Could not decode '{source_name}' as text.") from error
