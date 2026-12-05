"""Extract ordered document text from UTF-8 HTML without running a browser."""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from agentic_rag.data_platform.office_package import OfficeError, SectionBuilder
from agentic_rag.data_platform.parsing import ParseLimits

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "thead",
        "tr",
        "ul",
    }
)
_OMIT_TAGS = frozenset(
    {"head", "script", "style", "template", "noscript", "iframe", "svg", "form", "nav"}
)
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


def _hidden(attrs):
    """Recognize explicit hidden markup without evaluating CSS or running scripts."""
    values = dict(attrs)
    return (
        "hidden" in values
        or (values.get("aria-hidden") or "").lower() == "true"
        or re.search(
            r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)(?:\s*!important)?\s*(?:;|$)",
            values.get("style") or "",
            re.IGNORECASE,
        )
        is not None
    )


@dataclass
class _Table:
    headers: list[tuple[str, int]] = field(default_factory=list)
    in_header: bool = False


class _Sections(HTMLParser):
    def __init__(self, limits: ParseLimits) -> None:
        super().__init__(convert_charrefs=True)
        self._builder = SectionBuilder(limits)
        self._limits = limits
        self._omitted: list[str] = []
        self._pieces: list[str] = []
        self._line = 1
        self._nodes = 0
        self._chars = 0
        self._in_row = False
        self._row_cells = 0
        self._tables: list[_Table] = []

    def _visit(self) -> None:
        self._nodes += 1
        if self._nodes > self._limits.max_xml_nodes:
            raise OfficeError("html_structure")

    def _flush(self) -> None:
        """Keep explicit table headers with each body row before independent chunking."""
        text = " ".join("".join(self._pieces).split())
        locator = {"format": "html", "line": self._line}
        if text and self._in_row and self._tables:
            table = self._tables[-1]
            if table.in_header:
                table.headers.append((text, self._line))
            elif table.headers:
                text = "\n".join([*(row for row, _ in table.headers), text])
                locator.update(
                    table_header_start_line=table.headers[0][1],
                    table_header_end_line=table.headers[-1][1],
                    table_header_rows=len(table.headers),
                )
        self._builder.add(text, locator)
        self._pieces.clear()

    def handle_starttag(self, tag, attrs):
        self._visit()
        if self._omitted or tag in _OMIT_TAGS or _hidden(attrs):
            if (
                not self._omitted
                and not self._in_row
                and (tag in _BLOCK_TAGS or tag in _OMIT_TAGS)
            ):
                self._flush()
            if tag not in _VOID_TAGS:
                self._omitted.append(tag)
            if len(self._omitted) > 128:
                raise OfficeError("html_structure")
            return
        elif tag == "table":
            self._flush()
            self._tables.append(_Table())
            if len(self._tables) > 128:
                raise OfficeError("html_structure")
        elif tag == "thead" and self._tables:
            self._flush()
            self._tables[-1].in_header = True
        elif tag == "tr":
            self._flush()
            self._line = self.getpos()[0]
            self._in_row = True
            self._row_cells = 0
        elif tag in {"td", "th"}:
            has_previous_cell = bool(self._row_cells if self._in_row else self._pieces)
            if has_previous_cell:
                self._pieces.append(" | ")
            self._row_cells += 1
        elif self._in_row and tag in _BLOCK_TAGS:
            # Formatting inside a cell must not separate its label and values.
            self._pieces.append(" ")
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        self._visit()
        if self._omitted:
            if tag == self._omitted[-1]:
                self._omitted.pop()
        elif tag == "table":
            self._flush()
            if self._tables:
                self._tables.pop()
        elif tag == "thead" and self._tables:
            self._flush()
            self._tables[-1].in_header = False
        elif tag == "tr":
            self._flush()
            self._in_row = False
        elif self._in_row and tag in _BLOCK_TAGS:
            self._pieces.append(" ")
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        self._visit()
        if self._omitted:
            return
        self._chars += len(data)
        if self._chars > self._limits.max_chars:
            raise OfficeError("characters")
        if self._pieces or data.strip():
            if not self._pieces:
                self._line = self.getpos()[0]
            self._pieces.append(data)

    def collect(self, source: str) -> dict:
        self.feed(source)
        self.close()
        if self._omitted:
            raise OfficeError("html_structure")
        self._flush()
        if not self._builder.sections:
            raise OfficeError("html_empty")
        return self._builder.finish()


def parse_html(content: bytes, limits: ParseLimits) -> dict:
    """Return bounded text with source line locators or a safe extraction error.

    Scripts, styles, forms, navigation, embedded resources and their text are
    omitted. Inline markup preserves adjoining text and rows retain separators.
    Explicit thead rows are repeated beside body rows with header line locators;
    column meaning is never inferred when a table has no explicit header section.
    The supervised worker supplies the process deadline and original byte cap.
    """
    try:
        source = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise OfficeError("html_utf8") from None
    return _Sections(limits).collect(source)
