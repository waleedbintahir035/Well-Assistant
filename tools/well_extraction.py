"""Tool interface for extracting all available data from an uploaded well report."""

from rag.extraction import extract_uploaded_well_data


EXTRACT_WELL_DATA_TOOL = {
    "type": "function",
    "function": {
        "name": "extract_well_data",
        "description": (
            "Extract all available text, headings, and table rows from the active uploaded "
            "PDF or DOCX report into dynamic JSON, preserving original values and page sources."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_document": {
                    "type": "string",
                    "description": "Optional uploaded filename; defaults to the active upload.",
                },
            },
            "required": [],
        },
    },
}


def extract_well_data(source_document=None):
    """Extract the active upload, or a selected uploaded filename, into JSON."""
    return extract_uploaded_well_data(source_document)
