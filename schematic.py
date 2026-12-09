"""Collect what a report says about the well's hardware, ready to be drawn as a schematic.

Reads the rows already extracted into the structured store (casing strings, perforations, plugs, section
mills, casing punches, wellhead). Nothing is guessed: an item without usable depths is left out and listed
in `warnings`, and an item whose base is above its top is kept but flagged. Depths are measured depth (MD).
"""

import json
import re

from rag.settings import STRUCTURED_DB_PATH
from rag.structured_store import connect


def _number(value):
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _item(row, data, label, top_key="md_top_ft", base_key="md_base_ft"):
    top, base = _number(data.get(top_key)), _number(data.get(base_key))
    item = {"label": label, "top": top, "base": base, "page": row["page_number"], "flags": []}
    if top is not None and base is not None and base < top:
        item["flags"].append("Base is shallower than the top")
    return item


def build_schematic(source_name, db_path=STRUCTURED_DB_PATH):
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT section, page_number, record_json FROM well_records WHERE source_name = ? ORDER BY id",
            (source_name,),
        ).fetchall()
    result = {"document": source_name, "unit": "ft", "casings": [], "perforations": [], "plugs": [], "cuts": [],
              "tubing": [], "packers": [], "wellhead": None, "warnings": []}
    for row in rows:
        try:
            data = json.loads(row["record_json"]).get("data") or {}
        except ValueError:
            continue
        section = row["section"]
        if section == "Hole Casing Data":
            item = _item(row, data, str(data.get("string_type") or "Casing"))
            item.update(size=_number(data.get("string_size_in")), hole=_number(data.get("hole_size_in")),
                        toc=_number(data.get("toc_ft")))
            target = result["casings"]
        elif section == "Perforation":
            item = _item(row, data, str(data.get("shot_type") or "Perforation"))
            target = result["perforations"]
        elif section in ("Solid Plug", "Cement Plug"):
            item = _item(row, data, str(data.get("plug_type") or data.get("placement_method") or section))
            item["kind"] = section
            target = result["plugs"]
        elif section in ("Section Mill", "Casing Punch"):
            item = _item(row, data, str(data.get("string_type") or section))
            item["kind"] = section
            target = result["cuts"]
        elif section == "Wellhead":
            result["wellhead"] = {"type": data.get("type"), "slots": data.get("slots"), "page": row["page_number"]}
            continue
        elif re.search(r"tubing|tbg", section, re.I) or re.search(r"packer", section, re.I):
            is_packer = bool(re.search(r"packer", section, re.I))
            item = _item(row, data, str(data.get("description") or data.get("string_type") or data.get("packer_type") or section))
            if is_packer and item["top"] is None:   # a packer is often given at a single depth
                item["top"] = _number(data.get("md_ft") or data.get("depth_ft") or data.get("md_set_ft"))
                item["base"] = item["top"]
            size_key = next((k for k in data if re.search(r"size|od", k, re.I) and _number(data[k]) is not None), None)
            item["size"] = _number(data[size_key]) if size_key else None
            target = result["packers" if is_packer else "tubing"]
        else:
            continue
        if item["top"] is None or item["base"] is None:
            result["warnings"].append(f"{section} on page {item['page']} has no usable depths, so it is not drawn.")
            continue
        target.append(item)
    depths = [value for group in ("casings", "perforations", "plugs", "cuts", "tubing", "packers") for item in result[group]
              for value in (item["top"], item["base"])]
    result["max_depth"] = max(depths) if depths else None
    result["empty"] = not depths
    return result
