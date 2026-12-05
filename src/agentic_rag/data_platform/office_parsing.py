"""DOCX body/header/footer extraction using python-docx, without page guesses.

Paragraphs and tables retain order. Classic charts and embedded raster images
retain their host positions. Fields, revisions and unsupported containers fail.
"""

import io
from collections.abc import Iterator

from docx import Document
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from agentic_rag.data_platform.office_charts import (
    PICTURE_NS,
    OfficeDrawings,
    chart_reference,
    drawing_content,
    image_reference,
)
from agentic_rag.data_platform.office_package import (
    OfficeError,
    SectionBuilder,
    cell_text,
    join_bounded,
    safe_xml,
)
from agentic_rag.data_platform.parsing import DOCX_TYPE, ParseLimits

WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{" + WORD_NS + "}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
PIC = "{" + PICTURE_NS + "}"
UNSUPPORTED_WORD_TAGS = frozenset(
    W + name
    for name in (
        "pict",
        "object",
        "altChunk",
        "subDoc",
        "footnoteReference",
        "endnoteReference",
        "commentReference",
        "ins",
        "del",
        "moveFrom",
        "moveTo",
        "fldChar",
        "fldSimple",
        "instrText",
        "sdt",
        "sym",
        "ruby",
        "contentPart",
        "customXml",
        "smartTag",
        "txbxContent",
    )
)


def parse_docx(content: bytes, parts: dict[str, bytes], limits: ParseLimits) -> dict:
    """Extract ordered paragraphs, nested tables and all header/footer variants.

    Linked headers/footers are recorded once per referencing section; locators
    identify both the section and concrete package part. Never fetch hyperlinks
    or infer physical pages. Missing text-bearing unsupported parts fail closed.
    """
    if "word/document.xml" not in parts:
        raise OfficeError("invalid")
    drawing_parts = set()
    for name, data in parts.items():
        if not name.startswith("word/") or not name.endswith(".xml"):
            continue
        root = safe_xml(data, limits)
        for node in root.iter():
            if node.tag == W + "drawing":
                drawing_parts.add(name)
            if node.tag in UNSUPPORTED_WORD_TAGS or node.tag in {
                "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath",
                "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMathPara",
            }:
                raise OfficeError("unsupported")
        if name in {
            "word/footnotes.xml",
            "word/endnotes.xml",
            "word/comments.xml",
        } and any(node.tag == W + "t" and node.text for node in root.iter()):
            raise OfficeError("unsupported")
    document = Document(io.BytesIO(content))
    builder = SectionBuilder(limits)
    drawings = OfficeDrawings(parts, limits, DOCX_TYPE)
    _blocks(
        document,
        builder,
        {"format": "docx", "part": "word/document.xml", "region": "body"},
        drawings,
    )
    drawing_parts.discard("word/document.xml")
    if len(document.sections) > limits.max_sections:
        raise OfficeError("structure")
    for number, section in enumerate(document.sections, 1):
        for variant in (
            "header",
            "first_page_header",
            "even_page_header",
            "footer",
            "first_page_footer",
            "even_page_footer",
        ):
            container = getattr(section, variant)
            # Do not cause python-docx to create absent header/footer definitions.
            definition = (
                container._get_or_add_definition()
                if container._has_definition
                else _inherited_definition(container)
            )
            if definition is None:
                continue
            part = str(definition.partname).lstrip("/")
            _blocks(
                container,
                builder,
                {
                    "format": "docx",
                    "part": part,
                    "region": variant,
                    "word_section": number,
                },
                drawings,
            )
            drawing_parts.discard(part)
    if drawing_parts:
        raise OfficeError("unsupported")
    drawings.finish()
    return builder.finish()


def _inherited_definition(container):
    """Find an existing linked header/footer without mutating the package."""
    prior = container._prior_headerfooter
    while prior is not None:
        if prior._has_definition:
            return prior._definition
        prior = prior._prior_headerfooter
    return None


def _table_rows(
    table: Table, builder: SectionBuilder
) -> Iterator[tuple[int, list[_Cell], int]]:
    """Budget each logical row before expanding it and carry vertical merge anchors forward."""
    previous: dict[int, tuple[int, _Cell]] = {}
    for row in table.rows:
        leading, trailing = row.grid_cols_before, row.grid_cols_after
        if leading < 0 or trailing < 0:
            raise OfficeError("invalid")
        physical = row._tr.tc_lst
        spans = [cell.grid_span for cell in physical]
        if any(span < 1 for span in spans):
            raise OfficeError("invalid")
        builder.count_row(leading + sum(spans) + trailing)

        cells = []
        current = {}
        column = leading
        for element, span in zip(physical, spans, strict=True):
            if element.vMerge == "continue":
                anchor = previous.get(column)
                if anchor is None or anchor[0] != span:
                    raise OfficeError("invalid")
                cell = anchor[1]
            else:
                cell = _Cell(element, table)
            current[column] = span, cell
            cells.extend([cell] * span)
            column += span
        previous = current
        yield leading, cells, trailing


def _blocks(
    container, builder: SectionBuilder, locator: dict, package: OfficeDrawings
) -> None:
    paragraph_number = table_number = 0
    part = locator["part"]
    expected = set(container._element.iter(W + "drawing"))
    seen = set()
    relations = package.relationships(part) if expected else {}
    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            paragraph_number += 1
            location = {**locator, "paragraph": paragraph_number}
            builder.add(block.text, location)
            for drawing, drawing_locator in _paragraph_drawings(block, location):
                _add_drawing(drawing, builder, drawing_locator, package, relations)
                seen.add(drawing)
        elif isinstance(block, Table):
            table_number += 1
            for row_number, (leading, cells, trailing) in enumerate(
                _table_rows(block, builder), 1
            ):
                columns = leading + len(cells) + trailing
                location = {**locator, "table": table_number, "row": row_number}
                drawings = []
                builder.add_joined(
                    _word_row_fragments(
                        leading, cells, trailing, builder, location, drawings
                    ),
                    " | ",
                    {**location, "columns": columns},
                )
                # Merged grid cells can expose the same source drawing more than once.
                for drawing, drawing_locator in drawings:
                    if drawing not in seen:
                        _add_drawing(
                            drawing, builder, drawing_locator, package, relations
                        )
                        seen.add(drawing)
    if expected != seen:
        raise OfficeError("unsupported")


def _word_row_fragments(
    leading: int,
    cells: list[_Cell],
    trailing: int,
    builder: SectionBuilder,
    location: dict,
    drawings: list,
) -> Iterator[str]:
    """Emit cell labels in row order without assembling unbounded intermediate rows."""
    for number in range(1, leading + 1):
        yield f"C{number}=null"
    for number, cell in enumerate(cells, leading + 1):
        value = _cell_content(cell, builder, location, f"C{number}", 0, drawings)
        yield f"C{number}={cell_text(value)}"
    for number in range(leading + len(cells) + 1, leading + len(cells) + trailing + 1):
        yield f"C{number}=null"


def _cell_content(
    cell: _Cell,
    builder: SectionBuilder,
    locator: dict,
    cell_path: str,
    depth: int,
    drawings: list,
) -> str:
    return join_bounded(
        _cell_blocks(cell, builder, locator, cell_path, depth, drawings),
        "\n",
        builder.limits.max_chars - builder.characters,
    )


def _cell_blocks(
    cell: _Cell,
    builder: SectionBuilder,
    locator: dict,
    cell_path: str,
    depth: int,
    drawings: list,
) -> Iterator[str]:
    if depth > 8:
        raise OfficeError("structure")
    paragraph_number = table_number = 0
    for block in cell.iter_inner_content():
        if isinstance(block, Paragraph):
            paragraph_number += 1
            drawings.extend(
                _paragraph_drawings(
                    block,
                    {**locator, "cell_path": cell_path, "paragraph": paragraph_number},
                )
            )
            yield block.text
        elif isinstance(block, Table):
            table_number += 1
            for number, (leading, cells, _) in enumerate(
                _table_rows(block, builder), 1
            ):
                prefix = f"nested row {number}: "
                row_path = f"{cell_path}/T{table_number}/R{number}"
                yield prefix + join_bounded(
                    _nested_row_fragments(
                        cells, leading, builder, locator, row_path, depth + 1, drawings
                    ),
                    " | ",
                    builder.limits.max_chars - builder.characters - len(prefix),
                )


def _nested_row_fragments(
    cells: list[_Cell],
    leading: int,
    builder: SectionBuilder,
    locator: dict,
    row_path: str,
    depth: int,
    drawings: list,
) -> Iterator[str]:
    """Preserve relative labels and absolute column locations for nested cells."""
    for index, cell in enumerate(cells, 1):
        path = f"{row_path}/C{leading + index}"
        value = _cell_content(cell, builder, locator, path, depth, drawings)
        yield f"C{index}={cell_text(value)}"


def _paragraph_drawings(paragraph: Paragraph, locator: dict):
    for ordinal, drawing in enumerate(paragraph._p.findall(f"{W}r/{W}drawing"), 1):
        yield drawing, {**locator, "drawing": ordinal}


def _add_drawing(
    drawing,
    builder: SectionBuilder,
    locator: dict,
    package: OfficeDrawings,
    relations: dict,
) -> None:
    if len(drawing) != 1 or drawing[0].tag not in {WP + "inline", WP + "anchor"}:
        raise OfficeError("unsupported")
    frame = drawing[0]
    graphic = drawing_content(frame)
    if graphic.get("uri") == PICTURE_NS and graphic[0].tag == PIC + "pic":
        path = package.resolve_image(
            locator["part"], relations, image_reference(graphic[0], PIC)
        )
        package.add_image(
            path, builder, {**locator, "drawing_type": frame.tag.removeprefix(WP)}
        )
    else:
        relation_id = chart_reference(graphic)
        path = package.resolve(locator["part"], relations.get(relation_id), "chart")
        package.add_chart(path, builder, locator)
