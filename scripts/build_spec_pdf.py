from __future__ import annotations

import re
import sys
import textwrap
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Drawing
from reportlab.graphics.svgpath import SvgPath
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Preformatted,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rideops.concept import CONCEPT_NOTICE, CONCEPT_STATEMENT  # noqa: E402

OUTPUT_FILE = ROOT / "indrive-open-api-nigeria-specification.pdf"
SOURCES = (
    ("API contract", ROOT / "docs" / "api-contract.md"),
    ("Ride and delivery state machines", ROOT / "docs" / "ride-state-machine.md"),
    ("PostgreSQL persistence design", ROOT / "docs" / "postgresql-schema.md"),
    ("Product contract", ROOT / "docs" / "product-contract.md"),
)
FONT_PATHS = {
    "regular": Path("C:/Windows/Fonts/segoeui.ttf"),
    "bold": Path("C:/Windows/Fonts/segoeuib.ttf"),
    "italic": Path("C:/Windows/Fonts/segoeuii.ttf"),
    "bold_italic": Path("C:/Windows/Fonts/segoeuiz.ttf"),
    "display": Path("C:/Windows/Fonts/ARIALN.TTF"),
    "display_bold": Path("C:/Windows/Fonts/ARIALNB.TTF"),
}
BRAND_LOGO = ROOT / "src" / "rideops" / "static" / "brand" / "indrive-logo-dark.svg"
GREEN, DARK_GREEN, LIME, BEIGE, CHARCOAL, SOFT_CHARCOAL = (
    colors.HexColor(value)
    for value in ("#56BC37", "#3F8E38", "#B4ED00", "#FFFEF4", "#2F3C45", "#5B6B76")
)
PALE_GREEN, PAPER, RULE = (
    colors.HexColor(value) for value in ("#E8F9C9", "#FAF8EF", "#E6E2D3")
)
MOJIBAKE = {
    "\u2014": "-",
    "\u2013": "-",
    "\u201c": '"',
    "\u201d": '"',
    "\u2018": "'",
    "\u2019": "'",
    "\u2026": "...",
    "\u00a0": " ",
}


def register_fonts() -> None:
    for kind, filename in FONT_PATHS.items():
        if not filename.is_file():
            raise RuntimeError(f"Missing required font: {filename}")
        pdfmetrics.registerFont(TTFont(f"RideOps-{kind}", str(filename)))
    pdfmetrics.registerFontFamily(
        "RideOps",
        normal="RideOps-regular",
        bold="RideOps-bold",
        italic="RideOps-italic",
        boldItalic="RideOps-bold_italic",
    )


def clean(value: str) -> str:
    for broken, replacement in MOJIBAKE.items():
        value = value.replace(broken, replacement)
    return value.replace("\u2011", "-")


def markup(value: str) -> str:
    value = escape(clean(value.strip()))
    code_tokens: dict[str, str] = {}

    def preserve_code(match: re.Match[str]) -> str:
        token = f"CODETOKEN{len(code_tokens)}X"
        code_tokens[token] = match.group(1)
        return token

    value = re.sub(r"`([^`]+)`", preserve_code, value)
    value = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", value)
    value = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", value)
    for token, code in code_tokens.items():
        value = value.replace(token, f'<font name="RideOps-bold" color="#3F8E38">{code}</font>')
    value = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<link href="\2" color="#3F8E38">\1</link>', value)
    return re.sub(r"\[([^\]]+)\]\((?!https?://)[^)]+\)", r"\1", value)


def styles():
    result = getSampleStyleSheet()
    result.add(ParagraphStyle("Body", fontName="RideOps-regular", fontSize=9.2, leading=14, textColor=CHARCOAL, spaceAfter=7))
    result.add(ParagraphStyle("H1", fontName="RideOps-display_bold", fontSize=22, leading=28, textColor=CHARCOAL, spaceBefore=18, spaceAfter=10, keepWithNext=True))
    result.add(ParagraphStyle("H2", fontName="RideOps-bold", fontSize=14, leading=19, textColor=CHARCOAL, spaceBefore=15, spaceAfter=6, keepWithNext=True))
    result.add(ParagraphStyle("H3", fontName="RideOps-bold", fontSize=10.5, leading=15, textColor=DARK_GREEN, spaceBefore=10, spaceAfter=4, keepWithNext=True))
    result.add(ParagraphStyle("Table", fontName="RideOps-regular", fontSize=7.2, leading=9.3, textColor=CHARCOAL))
    result.add(ParagraphStyle("TableHead", fontName="RideOps-bold", fontSize=7.2, leading=9.3, textColor=colors.white))
    result.add(ParagraphStyle("Quote", fontName="RideOps-italic", fontSize=9, leading=14, textColor=SOFT_CHARCOAL, leftIndent=12, rightIndent=12, borderColor=GREEN, borderWidth=2, borderPadding=9, backColor=PALE_GREEN, spaceAfter=10))
    result.add(ParagraphStyle("SpecCode", fontName="Courier", fontSize=7.2, leading=9.2, leftIndent=8, rightIndent=8, borderColor=RULE, borderWidth=.5, borderPadding=8, backColor=PAPER, spaceAfter=10))
    result.add(ParagraphStyle("Eyebrow", fontName="RideOps-bold", fontSize=8, leading=10, textColor=DARK_GREEN))
    return result


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def is_separator(line: str) -> bool:
    values = cells(line)
    return bool(values) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in values)


def make_table(rows: list[list[str]], width: float, style_set) -> Table:
    count = max(len(row) for row in rows)
    rows = [row + [""] * (count - len(row)) for row in rows]
    weights = [max(8, min(42, max(len(row[column]) for row in rows))) for column in range(count)]
    rendered = [
        [Paragraph(markup(cell), style_set["TableHead"] if row_index == 0 else style_set["Table"]) for cell in row]
        for row_index, row in enumerate(rows)
    ]
    table = Table(rendered, colWidths=[width * weight / sum(weights) for weight in weights], repeatRows=1, hAlign="LEFT", splitByRow=1)
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), DARK_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), .35, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    commands.extend(("BACKGROUND", (0, row), (-1, row), BEIGE if row % 2 else PAPER) for row in range(1, len(rows)))
    table.setStyle(TableStyle(commands))
    return table


def render_markdown(source: str, width: float, style_set) -> list:
    story, lines, index, paragraph = [], clean(source).splitlines(), 0, []

    def flush() -> None:
        if paragraph:
            story.append(Paragraph(markup(" ".join(paragraph)), style_set["Body"]))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        if line.startswith("```"):
            flush()
            index += 1
            code = []
            while index < len(lines) and not lines[index].startswith("```"):
                code.append(lines[index])
                index += 1
            story.append(Preformatted("\n".join(textwrap.shorten(item, width=118, placeholder="...") for item in code), style_set["SpecCode"]))
        elif line.startswith("|") and index + 1 < len(lines) and is_separator(lines[index + 1]):
            flush()
            rows = [cells(line)]
            index += 2
            while index < len(lines) and lines[index].startswith("|"):
                rows.append(cells(lines[index]))
                index += 1
            story.extend((make_table(rows, width, style_set), Spacer(1, 10)))
            continue
        elif not line.strip():
            flush()
        elif line.startswith("> "):
            flush()
            story.append(Paragraph(markup(line[2:]), style_set["Quote"]))
        elif line.startswith("#"):
            flush()
            level = len(line) - len(line.lstrip("#"))
            story.append(Paragraph(markup(line[level:].strip()), style_set[{1: "H1", 2: "H2"}.get(level, "H3")]))
        elif line.startswith("- ") or re.match(r"^\d+\.\s", line):
            flush()
            item = line[2:] if line.startswith("- ") else re.sub(r"^\d+\.\s", "", line)
            index += 1
            while index < len(lines) and lines[index].startswith("  ") and lines[index].strip():
                item += " " + lines[index].strip()
                index += 1
            story.append(Paragraph(f"&bull;&nbsp;&nbsp;{markup(item)}", style_set["Body"]))
            continue
        else:
            paragraph.append(line.strip())
        index += 1
    flush()
    return story


def draw_logo(canvas, x: float, y: float, width: float) -> None:
    root = ElementTree.parse(BRAND_LOGO).getroot()
    _, _, source_width, source_height = [float(value) for value in root.attrib.get("viewBox", "0 0 99 24").split()]
    drawing = Drawing(source_width, source_height)
    for element in root.findall("{http://www.w3.org/2000/svg}path"):
        drawing.add(SvgPath(element.attrib["d"], fillColor=colors.HexColor(element.attrib.get("fill", "#141414")), strokeColor=None))
    scale = width / source_width
    canvas.saveState()
    canvas.translate(x, y + source_height * scale)
    canvas.scale(scale, -scale)
    renderPDF.draw(drawing, canvas, 0, 0)
    canvas.restoreState()


def cover(canvas, document) -> None:
    canvas.saveState()
    width, height = A4
    canvas.setFillColor(BEIGE)
    canvas.rect(0, 0, width, height, fill=1, stroke=0)
    canvas.setFillColor(GREEN)
    canvas.rect(0, height - 13, width, 13, fill=1, stroke=0)
    canvas.setFillColor(LIME)
    canvas.circle(width - 18, 115, 94, fill=1, stroke=0)
    canvas.setFillColor(GREEN)
    canvas.circle(width + 8, 105, 70, fill=1, stroke=0)
    canvas.setFillColor(PALE_GREEN)
    canvas.circle(width - 85, 75, 34, fill=1, stroke=0)
    draw_logo(canvas, 48, height - 89, 108)
    canvas.setFillColor(DARK_GREEN)
    canvas.roundRect(48, 50, 5, 66, 2.5, fill=1, stroke=0)
    canvas.restoreState()


def footer(canvas, document) -> None:
    canvas.saveState()
    width, height = A4
    draw_logo(canvas, 48, height - 30, 66)
    canvas.setStrokeColor(GREEN)
    canvas.setLineWidth(.8)
    canvas.line(48, height - 39, width - 48, height - 39)
    canvas.setStrokeColor(RULE)
    canvas.line(48, 32, width - 48, 32)
    canvas.setFont("RideOps-regular", 7.2)
    canvas.setFillColor(SOFT_CHARCOAL)
    canvas.drawString(48, 19, "PERSONAL CONCEPT  /  NOT AN INDRIVE PRODUCT  /  SIMULATED")
    canvas.setFont("RideOps-bold", 8)
    canvas.setFillColor(DARK_GREEN)
    canvas.drawRightString(width - 48, 19, str(document.page))
    canvas.restoreState()


def build_pdf() -> None:
    register_fonts()
    style_set = styles()
    width, height = A4
    margin = 48
    frame = Frame(margin, 46, width - margin * 2, height - 92, id="body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    document = BaseDocTemplate(
        str(OUTPUT_FILE),
        pagesize=A4,
        title="inDrive Open API Nigeria | API specification (personal concept)",
        author="Independent developer (personal concept, not inDrive)",
        subject="A personal concept of a public API for Nigerian developers; not an inDrive product",
        leftMargin=margin,
        rightMargin=margin,
        topMargin=46,
        bottomMargin=46,
    )
    document.addPageTemplates((
        PageTemplate(id="cover", frames=[frame], onPage=cover),
        PageTemplate(id="body", frames=[frame], onPage=footer),
    ))
    cover_style = ParagraphStyle("CoverTitle", fontName="RideOps-display_bold", fontSize=38, leading=43, alignment=TA_LEFT, textColor=CHARCOAL)
    cover_copy = ParagraphStyle("CoverCopy", fontName="RideOps-regular", fontSize=12, leading=18, alignment=TA_LEFT, textColor=SOFT_CHARCOAL)
    badge = ParagraphStyle("Badge", fontName="RideOps-bold", fontSize=8, leading=11, alignment=TA_LEFT, textColor=DARK_GREEN, backColor=PALE_GREEN, borderPadding=7)
    cover_eyebrow = ParagraphStyle("CoverEyebrow", parent=style_set["Eyebrow"], fontSize=10, leading=13, textColor=DARK_GREEN)
    cover_note = ParagraphStyle("CoverNote", parent=cover_copy, fontSize=9, leading=14)
    story = [
        Spacer(1, 112),
        Paragraph("A CONCEPT FOR DEVELOPERS IN NIGERIA", cover_eyebrow),
        Spacer(1, 10),
        Paragraph("inDrive Open API Nigeria<br/>API specification", cover_style),
        Spacer(1, 18),
        Paragraph("Rides and parcel deliveries with a negotiated fare in naira, signed webhooks, and a self-serve sandbox.", cover_copy),
        Spacer(1, 24),
        Paragraph("PERSONAL CONCEPT PROJECT  |  NOT AN INDRIVE PRODUCT", badge),
        Spacer(1, 125),
        Paragraph(CONCEPT_STATEMENT, cover_note),
        NextPageTemplate("body"),
        PageBreak(),
        Paragraph("Contents", style_set["H1"]),
        Paragraph("API contract, lifecycle behavior, persistence architecture, and product behavior.", style_set["Body"]),
    ]
    for number, (title, _) in enumerate(SOURCES, 1):
        story.extend((Paragraph(f"{number:02d}", style_set["Eyebrow"]), Paragraph(title, style_set["H2"])))
    for title, source in SOURCES:
        if not source.is_file():
            raise FileNotFoundError(f"Missing specification source: {source}")
        story.extend((
            PageBreak(),
            Spacer(1, 28),
            Paragraph("PRODUCT SPECIFICATION", style_set["Eyebrow"]),
            Paragraph(title, style_set["H1"]),
            Paragraph(CONCEPT_NOTICE, style_set["Body"]),
            Spacer(1, 10),
        ))
        story.extend(render_markdown(source.read_text(encoding="utf-8"), width - margin * 2, style_set))
    document.build(story)


if __name__ == "__main__":
    build_pdf()
