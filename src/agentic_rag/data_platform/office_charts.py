"""Resolve Office drawing relationships and extract classic saved chart values."""

import posixpath
from collections.abc import Mapping
from xml.etree.ElementTree import Element

from agentic_rag.data_platform.office_package import (
    CHART_PART,
    CHART_WORKBOOK,
    DRAWING_PART,
    IMAGE_REL,
    NUMBER,
    REL_NS,
    OfficeError,
    SectionBuilder,
    cell_text,
    is_chart_package_part,
    office_image_mime,
    safe_xml,
)
from agentic_rag.data_platform.parsing import ParseLimits

CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
PICTURE_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
C = "{" + CHART_NS + "}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{" + REL_NS + "}"
REL_ID = R + "id"
PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DATA_TAGS = ("cat", "val", "xVal", "yVal", "bubbleSize")
PART_TYPES = {"chart": CHART_PART, "drawing": DRAWING_PART, "package": CHART_WORKBOOK}


def drawing_content(frame: Element) -> Element:
    """Return the single graphic-data container from an inline or anchored frame."""
    graphics = frame.findall(A + "graphic")
    if len(graphics) != 1 or len(graphics[0]) != 1:
        raise OfficeError("unsupported")
    graphic = graphics[0][0]
    if graphic.tag != A + "graphicData" or len(graphic) != 1:
        raise OfficeError("unsupported")
    return graphic


def chart_reference(graphic: Element) -> str | None:
    """Read a classic chart reference from its graphic-data container."""
    if graphic.get("uri") != CHART_NS or graphic[0].tag != C + "chart":
        raise OfficeError("unsupported")
    return graphic[0].get(REL_ID)


def image_reference(picture: Element, namespace: str) -> str:
    """Require a single embedded raster blip and no alternative or linked picture."""
    fills = picture.findall(namespace + "blipFill")
    blips = list(picture.iter(A + "blip"))
    if len(fills) != 1 or len(blips) != 1 or blips[0] not in fills[0]:
        raise OfficeError("unsupported")
    blip = blips[0]
    relation_id = blip.get(R + "embed")
    if not relation_id or any(
        node is not blip or attr != R + "embed"
        for node in picture.iter()
        for attr in node.attrib
        if attr.startswith(R)
    ):
        raise OfficeError("unsupported")
    return relation_id


def _relationships_part(source: str) -> str:
    directory, filename = posixpath.split(source)
    return f"{directory}/_rels/{filename}.rels"


class OfficeDrawings:
    """Track package-local charts and images reached from supported host positions.

    Call ``finish`` before returning any sections. It rejects unclaimed parts and
    image relationships. An optional chart workbook is opaque.
    """

    def __init__(self, parts: dict[str, bytes], limits: ParseLimits, mime: str) -> None:
        self.parts = parts
        self.limits = limits
        self.mime = mime
        self.pending = {
            name
            for name in parts
            if is_chart_package_part(name, mime) or office_image_mime(name, mime)
        }
        self.used_image_links: set[tuple[str, str]] = set()

    def relationships(self, source: str) -> dict[str, Element]:
        """Read the relationship sidecar for a package part, if present."""
        path = _relationships_part(source)
        if path not in self.parts:
            return {}
        root = safe_xml(self.parts[path], self.limits)
        if root.tag != PACKAGE_REL + "Relationships":
            raise OfficeError("invalid")
        relationships = {}
        for child in root:
            relation = child.get("Id")
            if (
                child.tag != PACKAGE_REL + "Relationship"
                or not relation
                or relation in relationships
            ):
                raise OfficeError("invalid")
            relationships[relation] = child
        self.pending.discard(path)
        return relationships

    def resolve(self, source: str, relationship: Element | None, kind: str) -> str:
        """Resolve a typed internal relationship or raise a safe package error."""
        if relationship is None:
            raise OfficeError("invalid")
        if (
            relationship.get("Type") != f"{REL_NS}/{kind}"
            or relationship.get("TargetMode", "Internal") != "Internal"
        ):
            raise OfficeError("unsupported")
        target = relationship.get("Target", "")
        if (
            not target
            or target.startswith("//")
            or any(char in target for char in "\\:#?%")
        ):
            raise OfficeError("unsafe")
        path = posixpath.normpath(
            target[1:]
            if target.startswith("/")
            else posixpath.join(posixpath.dirname(source), target)
        )
        is_supported = (
            office_image_mime(path, self.mime)
            if kind == "image"
            else PART_TYPES[kind].fullmatch(path)
        )
        if not is_supported or path.partition("/")[0] != source.partition("/")[0]:
            raise OfficeError("unsupported")
        if path not in self.parts:
            raise OfficeError("invalid")
        return path

    def resolve_image(self, source: str, relations: dict, relation_id: str) -> str:
        """Resolve and record a picture relationship from its concrete host part."""
        path = self.resolve(source, relations.get(relation_id), "image")
        self.used_image_links.add((_relationships_part(source), relation_id))
        return path

    def add_image(self, path: str, builder: SectionBuilder, locator: dict) -> None:
        """Emit one ordered image placeholder with its host locator."""
        builder.add_image(path, self.parts[path], locator)
        self.pending.discard(path)

    def add_chart(
        self, path: str, builder: SectionBuilder, locator: Mapping[str, str | int]
    ) -> None:
        """Append title and series points, retaining saved values and point indices."""
        root = safe_xml(self.parts[path], self.limits)
        if root.tag != C + "chartSpace" or any(
            root.find(C + tag) is not None for tag in ("userShapes", "pivotSource")
        ):
            raise OfficeError("unsupported")
        self._check_workbook(path, root)
        chart = root.find(C + "chart")
        if chart is None:
            raise OfficeError("invalid")
        plot = chart.find(C + "plotArea")
        series = [] if plot is None else plot.findall(f"*/{C}ser")
        if not series:
            raise OfficeError("unsupported")
        chart_locator = {**locator, "chart_part": path}
        title = chart.find(f"{C}title/{C}tx")
        if title is not None:
            builder.add(
                f"chart_title={cell_text(_chart_text(title, self.limits))}",
                chart_locator,
            )
        for ordinal, item in enumerate(series, 1):
            _add_series(item, builder, {**chart_locator, "chart_series": ordinal})
        self.pending.discard(path)

    def _check_workbook(self, path: str, root: Element) -> None:
        relations = self.relationships(path)
        references = root.findall(C + "externalData")
        if not references and not relations:
            return
        if len(references) != 1 or len(relations) != 1:
            raise OfficeError("unsupported")
        workbook = self.resolve(
            path, relations.get(references[0].get(REL_ID)), "package"
        )
        self.pending.discard(workbook)

    def finish(self) -> None:
        """Reject package parts that were never reached from a supported host."""
        if self.pending:
            raise OfficeError("unsupported")
        for name, data in self.parts.items():
            if not name.lower().endswith(".rels"):
                continue
            for relationship in safe_xml(data, self.limits):
                if (
                    relationship.get("Type") == IMAGE_REL
                    and (name, relationship.get("Id")) not in self.used_image_links
                ):
                    raise OfficeError("unsupported")


def _chart_text(node: Element, limits: ParseLimits) -> str:
    value = node.find(C + "v")
    if value is not None:
        return value.text or ""
    rich = node.find(C + "rich")
    if rich is not None:
        return "\n".join(
            "".join(text.text or "" for text in paragraph.iter(A + "t"))
            for paragraph in rich.findall(A + "p")
        )
    _, points = _data_points(node, limits)
    if set(points) != {0}:
        raise OfficeError("unsupported")
    return points[0]


def _add_series(node: Element, builder: SectionBuilder, locator: dict) -> None:
    name = node.find(C + "tx")
    fields = {}
    indices = set()
    for tag in DATA_TAGS:
        sources = node.findall(C + tag)
        if not sources:
            continue
        if len(sources) != 1:
            raise OfficeError("invalid")
        number_format, points = _data_points(sources[0], builder.limits)
        fields[tag] = (number_format, points)
        indices.update(points)
    if not ("val" in fields or {"xVal", "yVal"} <= fields.keys()):
        raise OfficeError("unsupported")
    label = (
        f" | series={cell_text(_chart_text(name, builder.limits))}"
        if name is not None
        else ""
    )
    for index in sorted(indices):
        builder.count_row(len(fields))
        values = ["chart_data=cache_unverified" + label]
        for tag, (number_format, points) in fields.items():
            value = f"{tag}={cell_text(points.get(index))}"
            if number_format is not None:
                value += f"; number_format={cell_text(number_format)}"
            values.append(value)
        builder.add(" | ".join(values), {**locator, "chart_point": index})


def _data_points(
    source: Element, limits: ParseLimits
) -> tuple[str | None, dict[int, str]]:
    if len(source) != 1:
        raise OfficeError("unsupported")
    data = source[0]
    cache_tag = {C + "numRef": "numCache", C + "strRef": "strCache"}.get(data.tag)
    if cache_tag:
        data = data.find(C + cache_tag)
        if data is None:
            raise OfficeError("unsupported")
    if data.tag not in {
        C + tag for tag in ("numCache", "strCache", "numLit", "strLit")
    }:
        raise OfficeError("unsupported")
    numeric = data.tag in {C + "numCache", C + "numLit"}
    count_node = data.find(C + "ptCount")
    count = limits.max_rows if count_node is None else int(count_node.attrib["val"])
    if not 0 < count <= limits.max_rows:
        raise OfficeError("structure" if count > limits.max_rows else "unsupported")
    points = {}
    for point in data.findall(C + "pt"):
        index = int(point.attrib["idx"])
        if not 0 <= index < count or index in points:
            raise OfficeError("invalid")
        value = point.find(C + "v")
        if value is None or (numeric and not NUMBER.fullmatch(value.text or "")):
            raise OfficeError("unsupported")
        points[index] = value.text or ""
    if not points:
        raise OfficeError("unsupported")
    return data.findtext(C + "formatCode") if numeric else None, points
