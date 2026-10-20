from __future__ import annotations

import re
import textwrap
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Preformatted, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = ROOT / "indrive-ride-operations-api-specification.pdf"
SOURCES = (
    ("API contract", ROOT / "docs" / "api-contract.md"),
    ("Ride and delivery state machines", ROOT / "docs" / "ride-state-machine.md"),
    ("PostgreSQL persistence design", ROOT / "docs" / "postgresql-schema.md"),
    ("inDrive integration contract (proposal)", ROOT / "docs" / "indrive-integration-contract.md"),
)
FONT_PATHS = {"regular": Path("C:/Windows/Fonts/arial.ttf"), "bold": Path("C:/Windows/Fonts/arialbd.ttf"), "italic": Path("C:/Windows/Fonts/ariali.ttf"), "bold_italic": Path("C:/Windows/Fonts/arialbi.ttf")}
INK, SLATE, MINT, PALE_MINT, PAPER, RULE = (colors.HexColor(value) for value in ("#102A43", "#486581", "#14B8A6", "#E6FFFA", "#F7FAFC", "#D9E2EC"))
MOJIBAKE = {"â€”": "-", "â€“": "-", "â€œ": '"', "â€": '"', "â€˜": "'", "â€™": "'", "â€¦": "...", "Â ": " "}


def register_fonts() -> None:
    for kind, filename in FONT_PATHS.items():
        if not filename.is_file():
            raise RuntimeError(f"Missing required font: {filename}")
        pdfmetrics.registerFont(TTFont(f"Arial-{kind}", str(filename)))
    pdfmetrics.registerFontFamily("Arial", normal="Arial-regular", bold="Arial-bold", italic="Arial-italic", boldItalic="Arial-bold_italic")


def clean(value: str) -> str:
    for broken, replacement in MOJIBAKE.items():
        value = value.replace(broken, replacement)
    return value.replace("\u2011", "-").replace("\u2013", "-").replace("\u2014", "-")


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
        value = value.replace(token, f'<font name="Arial-bold" color="#0F766E">{code}</font>')
    return re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<link href="\2" color="#0F766E">\1</link>', value)


def styles():
    result = getSampleStyleSheet()
    result.add(ParagraphStyle("Body", fontName="Arial-regular", fontSize=9.2, leading=14, textColor=INK, spaceAfter=7))
    result.add(ParagraphStyle("H1", fontName="Arial-bold", fontSize=21, leading=27, textColor=INK, spaceBefore=18, spaceAfter=10, keepWithNext=True))
    result.add(ParagraphStyle("H2", fontName="Arial-bold", fontSize=14, leading=19, textColor=INK, spaceBefore=15, spaceAfter=6, keepWithNext=True))
    result.add(ParagraphStyle("H3", fontName="Arial-bold", fontSize=10.5, leading=15, textColor=SLATE, spaceBefore=10, spaceAfter=4, keepWithNext=True))
    result.add(ParagraphStyle("Table", fontName="Arial-regular", fontSize=7.2, leading=9.3, textColor=INK))
    result.add(ParagraphStyle("TableHead", fontName="Arial-bold", fontSize=7.2, leading=9.3, textColor=colors.white))
    result.add(ParagraphStyle("Quote", fontName="Arial-italic", fontSize=9, leading=14, textColor=SLATE, leftIndent=12, rightIndent=12, borderColor=MINT, borderWidth=2, borderPadding=9, backColor=PALE_MINT, spaceAfter=10))
    result.add(ParagraphStyle("SpecCode", fontName="Courier", fontSize=7.2, leading=9.2, leftIndent=8, rightIndent=8, borderColor=RULE, borderWidth=.5, borderPadding=8, backColor=PAPER, spaceAfter=10))
    result.add(ParagraphStyle("Eyebrow", fontName="Arial-bold", fontSize=8, leading=10, textColor=MINT))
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
    rendered = [[Paragraph(markup(cell), style_set["TableHead"] if row_index == 0 else style_set["Table"]) for cell in row] for row_index, row in enumerate(rows)]
    table = Table(rendered, colWidths=[width * weight / sum(weights) for weight in weights], repeatRows=1, hAlign="LEFT", splitByRow=1)
    commands = [("BACKGROUND", (0, 0), (-1, 0), INK), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), .35, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
    commands.extend(("BACKGROUND", (0, row), (-1, row), PAPER) for row in range(2, len(rows), 2))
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
            flush(); index += 1; code = []
            while index < len(lines) and not lines[index].startswith("```"):
                code.append(lines[index]); index += 1
            story.append(Preformatted("\n".join(textwrap.shorten(item, width=118, placeholder="...") for item in code), style_set["SpecCode"]))
        elif line.startswith("|") and index + 1 < len(lines) and is_separator(lines[index + 1]):
            flush(); rows = [cells(line)]; index += 2
            while index < len(lines) and lines[index].startswith("|"):
                rows.append(cells(lines[index])); index += 1
            story.extend((make_table(rows, width, style_set), Spacer(1, 10))); continue
        elif not line.strip(): flush()
        elif line.startswith("> "):
            flush(); story.append(Paragraph(markup(line[2:]), style_set["Quote"]))
        elif line.startswith("#"):
            flush(); level = len(line) - len(line.lstrip("#")); story.append(Paragraph(markup(line[level:].strip()), style_set[{1: "H1", 2: "H2"}.get(level, "H3")]))
        elif line.startswith("- ") or re.match(r"^\d+\.\s", line):
            flush(); item = line[2:] if line.startswith("- ") else re.sub(r"^\d+\.\s", "", line); story.append(Paragraph(f"&bull;&nbsp;&nbsp;{markup(item)}", style_set["Body"]))
        else: paragraph.append(line.strip())
        index += 1
    flush(); return story


def cover(canvas, document) -> None:
    canvas.saveState(); width, height = A4
    canvas.setFillColor(INK); canvas.rect(0, 0, width, height, fill=1, stroke=0)
    canvas.setFillColor(MINT); canvas.circle(width - 45, height - 65, 120, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#173D5F")); canvas.circle(50, 70, 100, fill=1, stroke=0); canvas.restoreState()


def footer(canvas, document) -> None:
    canvas.saveState(); width, _ = A4; canvas.setStrokeColor(RULE); canvas.line(48, 32, width - 48, 32)
    canvas.setFont("Arial-regular", 7.5); canvas.setFillColor(SLATE); canvas.drawString(48, 19, "INDRIVE RIDE OPERATIONS API | API SPECIFICATION | DRAFT - PENDING INDRIVE CONTRACT APPROVAL"); canvas.drawRightString(width - 48, 19, str(document.page)); canvas.restoreState()


def build_pdf() -> None:
    register_fonts(); style_set = styles(); width, height = A4; margin = 48
    frame = Frame(margin, 46, width - margin * 2, height - 92, id="body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    document = BaseDocTemplate(str(OUTPUT_FILE), pagesize=A4, title="inDrive Ride Operations API | Specification", author="inDrive Ride Operations API", leftMargin=margin, rightMargin=margin, topMargin=46, bottomMargin=46)
    document.addPageTemplates((PageTemplate(id="cover", frames=[frame], onPage=cover), PageTemplate(id="body", frames=[frame], onPage=footer)))
    cover_style = ParagraphStyle("CoverTitle", fontName="Arial-bold", fontSize=30, leading=36, alignment=TA_CENTER, textColor=colors.white)
    center = ParagraphStyle("Center", fontName="Arial-regular", fontSize=12, leading=18, alignment=TA_CENTER, textColor=colors.HexColor("#D9E2EC"))
    story = [Spacer(1, 145), Paragraph("inDRIVE", ParagraphStyle("CoverEyebrow", parent=style_set["Eyebrow"], alignment=TA_CENTER, textColor=MINT)), Spacer(1, 14), Paragraph("Ride Operations<br/>API", cover_style), Spacer(1, 20), Paragraph("Ride and delivery operations: contract, lifecycle model, and persistence architecture", center), Spacer(1, 64), Paragraph("VERSION 1.0  |  OCTOBER 2026", ParagraphStyle("Badge", fontName="Arial-bold", fontSize=8, leading=10, alignment=TA_CENTER, textColor=INK, backColor=MINT, borderPadding=8)), NextPageTemplate("body"), PageBreak(), Paragraph("Contents", style_set["H1"]), Paragraph("API contract, lifecycle behavior, persistence architecture, and the proposed inDrive integration contract.", style_set["Body"])]
    for number, (title, _) in enumerate(SOURCES, 1):
        story.extend((Paragraph(f"{number:02d}", style_set["Eyebrow"]), Paragraph(title, style_set["H2"])))
    for title, source in SOURCES:
        if not source.is_file(): raise FileNotFoundError(f"Missing specification source: {source}")
        story.extend((PageBreak(), Spacer(1, 28), Paragraph("DESIGN DOCUMENT", style_set["Eyebrow"]), Paragraph(title, style_set["H1"]), Paragraph("Source material preserved with an edited technical-document layout.", style_set["Body"]), Spacer(1, 10)))
        story.extend(render_markdown(source.read_text(encoding="utf-8"), width - margin * 2, style_set))
    document.build(story)


if __name__ == "__main__": build_pdf()
