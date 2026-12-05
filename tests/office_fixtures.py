"""Build synthetic Office documents and images for extraction tests."""

import io
import zipfile

from docx import Document
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.data_source import (
    AxDataSource,
    NumData,
    NumVal,
    StrData,
    StrRef,
    StrVal,
)
from openpyxl.drawing.image import Image as WorksheetImage
from PIL import Image

from agentic_rag.data_platform.parsing import XLSX_TYPE


def word_fixture():
    """Build real DOCX with paragraphs, table, header and footer via python-docx."""
    document = Document()
    document.add_paragraph("财务分析：第一季度营业收入与经营现金流。")
    table = document.add_table(rows=2, cols=3)
    for cell, value in zip(
        table.rows[0].cells, ("季度", "营业收入", "备注"), strict=True
    ):
        cell.text = value
    for cell, value in zip(
        table.rows[1].cells, ("一季度", "170,899,152,276.34", ""), strict=True
    ):
        cell.text = value
    document.add_paragraph("这是表格后面的分析正文，需要保留来源顺序。")
    document.sections[0].header.paragraphs[0].text = "财务报告页眉"
    document.sections[0].footer.paragraphs[0].text = "内部资料页脚"
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def sheet_fixture():
    """Build a real XLSX without evaluating formulas or creating cached values."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "利润表"
    sheet.append(["指标", "金额", "备注"])
    sheet.append(["营业收入", 170899152276.34, None])
    sheet.append(["增长率", 0.1234, "保持空值与列边界"])
    sheet["B3"].number_format = "0.00%"
    sheet["B4"] = "=B2*2"
    sheet["A5"] = "合并说明"
    sheet.merge_cells("A5:C5")
    sheet.row_dimensions[3].hidden = True
    hidden = workbook.create_sheet("隐藏明细")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "不能静默丢失隐藏表内容"
    sheet.oddHeader.center.text = "报表页眉"
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def chart_sheet_fixture(*, save_cache=True, pictures=()):
    """Build an anchored XLSX chart with deliberately sparse saved values."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Quarterly revenue"
    sheet.append(["Quarter", "Revenue"])
    sheet.append(["Q1", 99])
    sheet.append(["Q2", 100])
    sheet.append(["Q3", 101])
    chart = BarChart()
    chart.title = "Revenue by quarter"
    chart.add_data(
        Reference(sheet, min_col=2, min_row=1, max_row=4), titles_from_data=True
    )
    series = chart.series[0]
    series.cat = AxDataSource(strRef=StrRef(f="'Quarterly revenue'!$A$2:$A$4"))
    if save_cache:
        series.cat.strRef.strCache = StrData(
            ptCount=3, pt=[StrVal(idx=index, v=f"Q{index + 1}") for index in range(3)]
        )
        series.val.numRef.numCache = NumData(
            formatCode="0.00",
            ptCount=3,
            pt=[NumVal(idx=2, v=101.25), NumVal(idx=0, v=100.25)],
        )
        series.tx.strRef.strCache = StrData(ptCount=1, pt=[StrVal(idx=0, v="Revenue")])
    sheet.add_chart(chart, "E5")
    for picture, anchor in pictures:
        sheet.add_image(WorksheetImage(io.BytesIO(picture)), anchor)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    content = output.getvalue()
    return alter_zip(
        content,
        replacements={
            "xl/charts/chart1.xml": lambda data: data.replace(
                b"100.25", b"100.250000000000001"
            )
        },
    )


def chart_word_fixture():
    """Attach the same saved chart in a Word paragraph, nested cell and header."""
    document = Document()
    sheet = chart_sheet_fixture()
    with zipfile.ZipFile(io.BytesIO(sheet)) as archive:
        chart_xml = archive.read("xl/charts/chart1.xml")
    relationship_ns = (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    )
    package = document.part.package
    embedded = Part(
        PackURI("/word/embeddings/chart-data.xlsx"), XLSX_TYPE, sheet, package
    )
    chart = Part(
        PackURI("/word/charts/chart1.xml"),
        "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
        chart_xml,
        package,
    )
    relation = chart.relate_to(embedded, f"{relationship_ns}/package")
    chart._blob = chart_xml.replace(
        b"</chartSpace>",
        f'<externalData xmlns:r="{relationship_ns}" r:id="{relation}"/></chartSpace>'.encode(),
    )
    body = document.add_paragraph("Quarterly revenue summary")
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    nested = cell.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
    header = document.sections[0].header.paragraphs[0]
    for ordinal, paragraph in enumerate((body, nested, header), 1):
        relation = paragraph.part.relate_to(chart, f"{relationship_ns}/chart")
        paragraph.add_run()._r.append(
            parse_xml(f'''<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
                xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
                xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"
                xmlns:r="{relationship_ns}"><wp:inline>
                <wp:extent cx="914400" cy="914400"/><wp:docPr id="{ordinal}" name="Chart {ordinal}"/>
                <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">
                <c:chart r:id="{relation}"/></a:graphicData></a:graphic>
                </wp:inline></w:drawing>''')
        )
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def alter_zip(content, *, replacements=None, added=None):
    """Rewrite fixture source XML; never mutate third-party implementation files."""
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            value = source.read(name)
            if replacements and name in replacements:
                value = replacements[name](value)
            target.writestr(name, value)
        for name, value in (added or {}).items():
            target.writestr(name, value)
    return output.getvalue()


def raster_fixture(image_format):
    """Encode an actual, decodable raster rather than a MIME signature fixture."""
    output = io.BytesIO()
    Image.new("RGB", (12, 8), "white").save(output, format=image_format)
    return output.getvalue()


def image_word_fixture(png, jpeg):
    """Embed PNG and JPEG bytes in the body, nested table, and header."""
    document = Document(io.BytesIO(chart_word_fixture()))
    paragraph = document.paragraphs[0]
    chart_run = paragraph.runs[1]
    picture_run = paragraph.add_run()
    picture_run.add_picture(io.BytesIO(png))
    chart_run._r.addprevious(picture_run._r)
    cell = document.tables[0].cell(0, 0).tables[0].cell(0, 0)
    cell.paragraphs[0].add_run().add_picture(io.BytesIO(jpeg))
    document.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(png))
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
