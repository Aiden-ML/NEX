"""Structured CSV/XLSX extraction with explicit cells and no formula evaluation.

Numbers retain stored XML lexemes, blanks remain null, and formula caches are
labelled as unverified cached values. Hidden rows/sheets are included. All output
uses explicit cell labels and pipes, rather than whitespace as a column boundary.
"""

import csv
import io
import posixpath
from datetime import date, datetime, time
from xml.etree.ElementTree import Element

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.xml.constants import XLSX as XLSX_WORKBOOK
from openpyxl.xml.constants import XLTX as XLTX_WORKBOOK

from agentic_rag.data_platform.office_charts import (
    REL_ID,
    OfficeDrawings,
    chart_reference,
    drawing_content,
    image_reference,
)
from agentic_rag.data_platform.office_package import (
    NUMBER,
    REL_NS,
    OfficeError,
    SectionBuilder,
    cell_text,
    safe_xml,
)
from agentic_rag.data_platform.parsing import XLSX_TYPE, ParseLimits

S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
XDR = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
ANCHOR_TAGS = {
    XDR + name for name in ("oneCellAnchor", "twoCellAnchor", "absoluteAnchor")
}
ANCHOR_CHILDREN = {
    XDR + name
    for name in ("from", "to", "pos", "ext", "graphicFrame", "pic", "clientData")
}


def parse_csv(content: bytes, limits: ParseLimits) -> dict:
    """Parse strict UTF-8 comma-separated records, including quoted newlines.

    Logical record and physical line ranges are both retained. Empty fields and
    ragged records keep their original widths; no header row is guessed. Other
    delimiters require conversion to comma CSV rather than heuristic guessing.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise OfficeError("utf8") from None
    if "\x00" in text:
        raise OfficeError("invalid")
    # This module runs only in the isolated worker; this global is not shared.
    csv.field_size_limit(limits.max_chars)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    builder = SectionBuilder(limits)
    previous_line = 0
    for ordinal, row in enumerate(reader, 1):
        builder.count_row(len(row))
        start_line, previous_line = previous_line + 1, reader.line_num
        builder.add_joined(
            (f"C{column}={cell_text(value)}" for column, value in enumerate(row, 1)),
            " | ",
            {
                "format": "csv",
                "row": ordinal,
                "line_start": start_line,
                "line_end": reader.line_num,
                "columns": len(row),
            },
            empty="[empty record]",
        )
    return builder.finish()


def _worksheet_parts(package: OfficeDrawings) -> list[str]:
    """Identify the canonical workbook's worksheet targets before loading it."""
    parts, limits = package.parts, package.limits
    manifest = safe_xml(parts["[Content_Types].xml"], limits)
    if any(
        item.get("ContentType") in {XLSX_WORKBOOK, XLTX_WORKBOOK}
        and item.get("PartName", "/xl/workbook.xml") != "/xl/workbook.xml"
        for item in manifest
    ):
        raise OfficeError("unsupported")
    workbook = safe_xml(parts["xl/workbook.xml"], limits)
    if workbook.tag != S + "workbook":
        raise OfficeError("invalid")
    targets = package.relationships("xl/workbook.xml")
    worksheets = []
    for sheet in _worksheet_records(workbook, "sheets", "sheet"):
        relation = targets[sheet.attrib[REL_ID]]
        if relation.get("Type") != REL_NS + "/worksheet":
            raise OfficeError("unsupported")
        target = relation.attrib["Target"]
        part = (
            target[1:] if target.startswith("/") else posixpath.normpath("xl/" + target)
        )
        if not part.startswith("xl/worksheets/") or not part.endswith(".xml"):
            raise OfficeError("unsupported")
        worksheets.append(part)
    if len(set(worksheets)) != len(worksheets):
        raise OfficeError("invalid")
    return worksheets


def _worksheet_records(root: Element, parent: str, child: str) -> list[Element]:
    """Require the loader's resource-bearing records in their worksheet container."""
    containers = root.findall(S + parent)
    if len(containers) > 1 or len(containers) != sum(
        node.tag.rsplit("}", 1)[-1] == parent for node in root.iter()
    ):
        raise OfficeError("invalid")
    records = list(containers[0]) if containers else []
    if any(record.tag != S + child for record in records) or len(records) != sum(
        1 for _ in root.iter(S + child)
    ):
        raise OfficeError("invalid")
    return records


def _worksheet_bounds(reference: str, limits: ParseLimits) -> tuple[int, int, int, int]:
    """Return a bounded cell rectangle. Whole rows and columns have no finite bounds."""
    left, top, right, bottom = range_boundaries(reference)
    if None in (left, top, right, bottom) or not (
        1 <= left <= right and 1 <= top <= bottom
    ):
        raise OfficeError("invalid")
    if right > limits.max_columns or bottom > limits.max_rows:
        raise OfficeError("structure")
    return left, top, right, bottom


def _sheet_cells(
    parts: dict[str, bytes],
    worksheet_parts: list[str],
    limits: ParseLimits,
    package: OfficeDrawings,
) -> dict:
    """Bound worksheet storage, merge work and hyperlink work before loading."""
    sheets = {}
    workbook_rows = workbook_cells = 0
    referenced_cells = {"mergeCell": 0, "hyperlink": 0}
    for name in worksheet_parts:
        root = safe_xml(parts[name], limits)
        if root.tag != S + "worksheet":
            raise OfficeError("invalid")
        for tag in (
            "legacyDrawing",
            "oleObjects",
            "controls",
            "extLst",
            "picture",
            "AlternateContent",
        ):
            if any(node.tag.rsplit("}", 1)[-1] == tag for node in root.iter()):
                raise OfficeError("unsupported")
        dimension = root.find(S + "dimension")
        if dimension is not None:
            _worksheet_bounds(dimension.attrib["ref"], limits)
        cells = {}
        prior_row = 0
        max_row = max_column = 0
        for row in _worksheet_records(root, "sheetData", "row"):
            number = int(row.attrib["r"])
            if not prior_row < number <= limits.max_rows:
                raise OfficeError("structure")
            prior_row = number
            prior_column = 0
            for cell in row:
                if cell.tag != S + "c":
                    raise OfficeError("invalid")
                coordinate = cell.attrib["r"]
                row_number, column = coordinate_to_tuple(coordinate)
                if (
                    row_number != number
                    or not prior_column < column <= limits.max_columns
                ):
                    raise OfficeError("structure")
                prior_column = column
                max_row = number
                max_column = max(max_column, column)
                cells[coordinate] = cell
                if len(cells) > limits.max_cells:
                    raise OfficeError("structure")
        for parent, child in (("mergeCells", "mergeCell"), ("hyperlinks", "hyperlink")):
            for record in _worksheet_records(root, parent, child):
                left, top, right, bottom = _worksheet_bounds(
                    record.attrib["ref"], limits
                )
                referenced_cells[child] += (right - left + 1) * (bottom - top + 1)
                if referenced_cells[child] > limits.max_cells:
                    raise OfficeError("structure")
                max_row = max(max_row, bottom)
                max_column = max(max_column, right)
        workbook_rows += max_row
        workbook_cells += max_row * max_column
        if workbook_rows > limits.max_rows or workbook_cells > limits.max_cells:
            raise OfficeError("structure")
        sheets[name] = cells, _sheet_drawing_anchors(root, name, package)
    return sheets


def _sheet_drawing_anchors(sheet, part: str, package: OfficeDrawings) -> list:
    """Resolve classic chart and picture anchors in drawing-part order."""
    drawings = sheet.findall(S + "drawing")
    relations = package.relationships(part)
    drawing_ids = {
        key for key, rel in relations.items() if rel.get("Type") == REL_NS + "/drawing"
    }
    if (
        len(drawings) != len(drawing_ids)
        or {item.get(REL_ID) for item in drawings} != drawing_ids
    ):
        raise OfficeError("unsupported")
    result = []
    for drawing in drawings:
        path = package.resolve(part, relations.get(drawing.get(REL_ID)), "drawing")
        root = safe_xml(package.parts[path], package.limits)
        if root.tag != XDR + "wsDr" or not len(root):
            raise OfficeError("unsupported")
        drawing_relations = package.relationships(path)
        used = set()
        for ordinal, anchor in enumerate(root, 1):
            shapes = [
                node
                for node in anchor
                if node.tag in {XDR + "graphicFrame", XDR + "pic"}
            ]
            if (
                anchor.tag not in ANCHOR_TAGS
                or any(child.tag not in ANCHOR_CHILDREN for child in anchor)
                or len(shapes) != 1
            ):
                raise OfficeError("unsupported")
            shape = shapes[0]
            is_image = shape.tag == XDR + "pic"
            if is_image:
                relation_id = image_reference(shape, XDR)
                target = package.resolve_image(path, drawing_relations, relation_id)
            else:
                relation_id = chart_reference(drawing_content(shape))
                target = package.resolve(
                    path, drawing_relations.get(relation_id), "chart"
                )
            used.add(relation_id)
            locator = {
                "region": "image" if is_image else "chart",
                "drawing_part": path,
                "drawing_anchor": ordinal,
            }
            for marker, key in (("from", "anchor_cell"), ("to", "anchor_end_cell")):
                position = anchor.find(XDR + marker)
                if position is not None:
                    row = int(position.findtext(XDR + "row"))
                    column = int(position.findtext(XDR + "col"))
                    if not (0 <= row < 1048576 and 0 <= column < 16384):
                        raise OfficeError("invalid")
                    locator[key] = f"{get_column_letter(column + 1)}{row + 1}"
            if is_image:
                _locate_image_anchor(anchor, locator)
            result.append((target, locator))
        if used != drawing_relations.keys():
            raise OfficeError("unsupported")
        package.pending.discard(path)
    return result


def _locate_image_anchor(anchor, locator: dict) -> None:
    anchor_type = anchor.tag.removeprefix(XDR)
    locator["anchor_type"] = anchor_type
    if anchor_type == "absoluteAnchor":
        positions = anchor.findall(XDR + "pos")
        if len(positions) != 1:
            raise OfficeError("invalid")
        for axis in ("x", "y"):
            locator[f"anchor_{axis}_emu"] = int(positions[0].attrib[axis])
    elif "anchor_cell" not in locator or (
        anchor_type == "twoCellAnchor" and "anchor_end_cell" not in locator
    ):
        raise OfficeError("invalid")


def parse_xlsx(content: bytes, parts: dict[str, bytes], limits: ParseLimits) -> dict:
    """Read actual worksheet values plus saved formula/cache/format metadata.

    No formulas, links or macros are executed. Source rows include all cells up
    to the sheet's occupied width; blank/interior rows and merged ranges remain
    explicit. Classic charts and raster image placeholders follow worksheet
    text in drawing order. Formula caches are labelled unverified.
    """
    if "xl/workbook.xml" not in parts or "xl/worksheets/sheet1.xml" not in parts:
        raise OfficeError("invalid")
    if any("comment" in name.lower() for name in parts):
        raise OfficeError("unsupported")
    package = OfficeDrawings(parts, limits, XLSX_TYPE)
    worksheet_parts = _worksheet_parts(package)
    sheet_cells = _sheet_cells(parts, worksheet_parts, limits, package)
    workbook = load_workbook(
        io.BytesIO(content), read_only=False, data_only=False, keep_links=False
    )
    builder = SectionBuilder(limits)
    try:
        if len(worksheet_parts) != len(workbook._sheets):
            raise OfficeError("invalid")
        for part, worksheet in zip(worksheet_parts, workbook._sheets, strict=True):
            if not isinstance(worksheet, Worksheet):
                raise OfficeError("unsupported")
            original, anchors = sheet_cells.pop(part)
            locator = {
                "format": "xlsx",
                "part": part,
                "sheet": worksheet.title,
                "sheet_state": worksheet.sheet_state,
            }
            row_count, column_count = worksheet.max_row, worksheet.max_column
            if (
                row_count > limits.max_rows
                or column_count > limits.max_columns
                or row_count * column_count > limits.max_cells
            ):
                raise OfficeError("structure")
            for row in worksheet.iter_rows():
                # A newly created empty sheet contains no data; don't invent A1.
                if not original and row_count == column_count == 1:
                    break
                builder.count_row(len(row))
                number = row[0].row
                builder.add_joined(
                    (
                        f"{cell.coordinate}={_value(cell, original.get(cell.coordinate))}"
                        for cell in row
                    ),
                    " | ",
                    {
                        **locator,
                        "row": number,
                        "cell_range": f"A{number}:{get_column_letter(column_count)}{number}",
                        "row_state": "hidden"
                        if worksheet.row_dimensions[number].hidden
                        else "visible",
                    },
                )
            for merged in worksheet.merged_cells.ranges:
                builder.add(
                    f"merged_cells={merged!s}; value_at={merged.start_cell.coordinate}",
                    {**locator, "region": "merged_cells", "cell_range": str(merged)},
                )
            for region in (
                "oddHeader",
                "oddFooter",
                "evenHeader",
                "evenFooter",
                "firstHeader",
                "firstFooter",
            ):
                container = getattr(worksheet, region)
                for position in ("left", "center", "right"):
                    text = getattr(container, position).text
                    if text:
                        builder.add(
                            text, {**locator, "region": region, "position": position}
                        )
            for target, anchor in anchors:
                location = {**locator, **anchor}
                if anchor["region"] == "image":
                    package.add_image(target, builder, location)
                else:
                    package.add_chart(target, builder, location)
    finally:
        workbook.close()
    if any(anchors for _, anchors in sheet_cells.values()):
        raise OfficeError("unsupported")
    package.finish()
    return builder.finish()


def _value(cell, original) -> str:
    """Retain stored numeric precision and mark every formula as uncomputed."""
    if original is not None and original.find(S + "f") is not None:
        if not isinstance(cell.value, str):
            raise OfficeError("unsupported")
        cached = original.find(S + "v")
        saved = (
            cell_text(cached.text)
            if cached is not None and cached.text is not None
            else "null"
        )
        return f"formula={cell_text(cell.value)} [not_calculated; cached={saved}; cache_unverified]"
    if cell.value is None:
        return "null"
    if isinstance(cell.value, (datetime, date, time)):
        return f"date={cell_text(cell.value.isoformat())}; number_format={cell_text(cell.number_format)}"
    if original is not None and original.attrib.get("t", "n") == "n":
        value = original.find(S + "v")
        if value is not None and value.text is not None:
            if not NUMBER.fullmatch(value.text):
                raise OfficeError("invalid")
            return f"{value.text}; number_format={cell_text(cell.number_format)}"
    return cell_text(cell.value)
