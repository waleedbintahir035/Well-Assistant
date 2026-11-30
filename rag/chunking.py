"""Split extracted paragraphs and tables into source-aware retrieval chunks."""

from .models import DocumentBlock


def chunk_document(document, max_chars=1800, overlap_chars=180):
    """Create chunks with source name, section, page, and content kind metadata."""
    chunks = []
    paragraph_buffer = []
    paragraph_meta = None

    def flush_paragraphs():
        """Turn the buffered paragraphs into bounded text chunks."""
        nonlocal paragraph_buffer, paragraph_meta
        if not paragraph_buffer or not paragraph_meta:
            return
        text = "\n".join(paragraph_buffer).strip()
        for part in _split_text(text, max_chars, overlap_chars):
            chunks.append(_make_chunk(document.source_name, document.source_path, paragraph_meta, part))
        paragraph_buffer = []
        paragraph_meta = None

    for block in document.blocks:
        if block.block_type == "table":
            flush_paragraphs()
            chunks.extend(_chunk_table(document.source_name, document.source_path, block, max_chars))
            continue
        meta = {
            "section": block.section or "Unclassified",
            "page_number": block.page_number,
            "block_type": "paragraph",
        }
        if paragraph_meta != meta or sum(len(part) for part in paragraph_buffer) + len(block.text) > max_chars:
            flush_paragraphs()
            paragraph_meta = meta
        paragraph_buffer.append(block.text)
    flush_paragraphs()
    return chunks


def _chunk_table(source_name, source_path, block, max_chars):
    """Group table rows without separating them from their headers or section."""
    header = " | ".join(block.headers)
    row_group = []
    current_size = len(header)
    chunks = []
    for row in block.rows:
        rendered = " | ".join(f"{name}: {value}" for name, value in zip(block.headers, row))
        if row_group and current_size + len(rendered) > max_chars:
            text = f"{block.section or 'Unclassified'}\n{header}\n" + "\n".join(row_group)
            chunks.append(_make_chunk(source_name, source_path, {
                "section": block.section or "Unclassified",
                "page_number": block.page_number,
                "block_type": "table",
                "table_index": block.table_index,
            }, text))
            row_group = []
            current_size = len(header)
        row_group.append(rendered)
        current_size += len(rendered)
    if row_group or not block.rows:
        text = f"{block.section or 'Unclassified'}\n{header}\n" + "\n".join(row_group)
        chunks.append(_make_chunk(source_name, source_path, {
            "section": block.section or "Unclassified",
            "page_number": block.page_number,
            "block_type": "table",
            "table_index": block.table_index,
        }, text))
    return chunks


def _make_chunk(source_name, source_path, metadata, text):
    """Attach consistent document metadata to one text chunk."""
    return {
        "text": text,
        "metadata": {
            "source_document": source_name,
            "source_path": source_path,
            "section": metadata["section"],
            "page_number": metadata["page_number"] if metadata["page_number"] is not None else -1,
            "block_type": metadata["block_type"],
            **({"table_index": metadata["table_index"]} if metadata.get("table_index") else {}),
        },
    }


def _split_text(text, max_chars, overlap_chars):
    """Split long paragraph text with a small overlap while preferring line breaks."""
    if len(text) <= max_chars:
        return [text]
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + max_chars // 2, end)
            if boundary > start:
                end = boundary
        part = text[start:end].strip()
        if part:
            chunks.append(part)
        if end >= len(text):
            break
        start = max(end - overlap_chars, start + 1)
    return chunks
