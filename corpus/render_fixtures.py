"""Deterministic source file writers used by the synthetic corpus generator."""

import csv
import html
import random
import zipfile
from pathlib import Path
from textwrap import wrap
from xml.sax.saxutils import escape

import reportlab
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

FONT_PATH = Path(reportlab.__file__).resolve().parent / "fonts" / "Vera.ttf"
OFFICE = "http://schemas.openxmlformats.org"
OFFICE_REL = OFFICE + "/officeDocument/2006/relationships"
NS_TYPES = OFFICE + "/package/2006/content-types"
NS_REL = OFFICE + "/package/2006/relationships"


def named_text(title, rows):
    return "\n\n".join([f"# {title}"] + [f"## {name}\n\n{text}" for name, text in rows]) + "\n"


def fixed_zip(path, files):
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            member = zipfile.ZipInfo(name, date_time=(2025, 1, 1, 0, 0, 0))
            archive.writestr(member, content.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)


def main_relation(path, kind):
    return f'<Relationships xmlns="{NS_REL}"><Relationship Id="rId1" Type="{OFFICE_REL}/{kind}" Target="{path}"/></Relationships>'


def content_types(parts):
    defaults = '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    entries = "".join(f'<Override PartName="/{file}" ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>' for file, kind in parts)
    return f'<Types xmlns="{NS_TYPES}">{defaults}{entries}</Types>'


def write_docx(path, title, rows):
    def paragraph(text, heading=None):
        props = f'<w:pPr><w:pStyle w:val="{heading}"/></w:pPr>' if heading else ""
        return f"<w:p>{props}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"

    body = paragraph(title, "Title") + "".join(paragraph(key, "Heading1") + paragraph(text) for key, text in rows)
    body += '<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="5000"/></w:tblGrid>'
    for cells in [rows[0], rows[1]]:
        body += "<w:tr>" + "".join(f"<w:tc><w:tcPr/>{paragraph(cell)}</w:tc>" for cell in cells) + "</w:tr>"
    body += "</w:tbl>"
    document = f'<w:document xmlns:w="{OFFICE}/wordprocessingml/2006/main"><w:body>{body}<w:sectPr/></w:body></w:document>'
    fixed_zip(path, {"[Content_Types].xml": content_types([("word/document.xml", "wordprocessingml.document.main")]),
                     "_rels/.rels": main_relation("word/document.xml", "officeDocument"),
                     "word/document.xml": document})


def write_xlsx(path, title, rows, sheet_name, numeric):
    def cell(address, value):
        if isinstance(value, (float, int)):
            return f'<c r="{address}"><v>{value}</v></c>'
        return f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    headers = ["Rubrique", "Texte d’origine", "Valeur"] if sheet_name == "Mesures" else ["Section", "Original text", "Value"]
    grid = [[title], headers] + [[key, value, numeric.get(key, "")] for key, value in rows]
    row_count = len(grid) + 1
    data = "".join(f'<row r="{index}">' + "".join(cell(f"{column}{index}", value) for column, value in zip("ABC", line)) + "</row>" for index, line in enumerate(grid, 1))
    cached = round(numeric[rows[1][0]] - numeric[rows[0][0]], 6)
    data += f'<row r="{row_count}">{cell(f"A{row_count}", "Delta")}<c r="C{row_count}"><f>C4-C3</f><v>{cached}</v></c></row>'
    sheet = f'<worksheet xmlns="{OFFICE}/spreadsheetml/2006/main"><sheetData>{data}</sheetData><mergeCells count="1"><mergeCell ref="A1:C1"/></mergeCells></worksheet>'
    workbook = f'<workbook xmlns="{OFFICE}/spreadsheetml/2006/main" xmlns:r="{OFFICE_REL}"><sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    fixed_zip(path, {"[Content_Types].xml": content_types([("xl/workbook.xml", "spreadsheetml.sheet.main"), ("xl/worksheets/sheet1.xml", "spreadsheetml.worksheet")]),
                     "_rels/.rels": main_relation("xl/workbook.xml", "officeDocument"), "xl/workbook.xml": workbook,
                     "xl/_rels/workbook.xml.rels": main_relation("worksheets/sheet1.xml", "worksheet"),
                     "xl/worksheets/sheet1.xml": sheet})


def write_raster(title, rows):
    width, height = 1160, 1320
    rng = random.Random(540)
    noise = bytes(rng.choice((241, 247, 248, 250, 251, 252, 253)) for _ in range(width * height))
    image = Image.frombytes("L", (width, height), noise)
    pen = ImageDraw.Draw(image)
    regular = ImageFont.truetype(str(FONT_PATH), 26)
    bold = ImageFont.truetype(str(FONT_PATH), 32)
    pen.text((52, 64), title, fill=25, font=bold)
    height = 142
    for key, text in rows:
        pen.text((52, height), key, fill=15, font=bold)
        height += 44
        for line in wrap(text, 72):
            pen.text((52, height), line, fill=37, font=regular)
            height += 38
        height += 22
    for _ in range(700):
        x, y = rng.randrange(1, 1150), rng.randrange(1, 1300)
        pen.point((x, y), fill=rng.randrange(150, 230))
    return image.rotate(0.56, resample=Image.Resampling.BICUBIC, fillcolor=245)


def write_record(path, title, rows, variant, sheet_name, numeric):
    if variant in ("md", "txt"):
        path.write_text(named_text(title, rows), encoding="utf-8", newline="\n")
    elif variant == "html":
        sections = "".join(f"<section><h2>{html.escape(key)}</h2><p>{html.escape(text)}</p></section>" for key, text in rows)
        path.write_text(f'<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title><h1>{html.escape(title)}</h1>{sections}', encoding="utf-8", newline="\n")
    elif variant == "csv":
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(["Key", "Original text"])
            writer.writerows([(title, ""), *rows])
    elif variant == "docx":
        write_docx(path, title, rows)
    elif variant == "xlsx":
        write_xlsx(path, title, rows, sheet_name, numeric)
    elif variant in ("scan", "png"):
        image = write_raster(title, rows)
        if variant == "png":
            image.save(path, format="PNG")
        else:
            doc = canvas.Canvas(str(path), invariant=True)
            doc.drawImage(ImageReader(image), 18, 37, width=550, height=720)
            doc.showPage()
            doc.save()
    else:
        doc = canvas.Canvas(str(path), invariant=True)
        doc.setFont("Helvetica-Bold", 16)
        doc.drawString(44, 786, title)
        top = 735
        for key, text in rows:
            doc.setFont("Helvetica-Bold", 12)
            doc.drawString(44, top, key)
            top -= 21
            doc.setFont("Helvetica", 11)
            for line in wrap(text, 87):
                doc.drawString(44, top, line)
                top -= 16
            top -= 18
        doc.showPage()
        doc.save()


def read_chart_scale(values):
    return max(values) + 2


def write_chart(path, title, tag, values):
    pdf = canvas.Canvas(str(path), invariant=True)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(45, 790, title)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(45, 750, f"{tag} — Essai de débit et de vibration / Flow and vibration test.")
    pdf.drawString(45, 730, "Mesures à 20 °C / Measurements at 20 °C.")
    pdf.drawString(45, 710, "La courbe se trouve sur la page suivante / The curve is on the following page.")
    pdf.showPage()

    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(55, 790, f"{tag} — Courbe de vibration / Vibration curve")
    left, bottom, wide, high = 100, 440, 330, 240
    scale = read_chart_scale(values)
    pdf.setFont("Helvetica", 10)
    for index in range(6):
        y = bottom + high * index / 5
        pdf.setStrokeColorRGB(0.85, 0.88, 0.93)
        pdf.line(left, y, left + wide, y)
        pdf.drawRightString(left - 8, y - 3, f"{scale * index / 5:.1f}")
    pdf.setStrokeColorRGB(0.12, 0.15, 0.2)
    pdf.line(left, bottom, left + wide, bottom)
    pdf.line(left, bottom, left, bottom + high)
    pdf.drawString(55, 702, "Vibration (mm/s RMS)")
    pdf.drawCentredString(left + wide / 2, bottom - 42, "Débit / Flow (L/min)")
    points = []
    for index, value in enumerate(values):
        x = left + wide * index / 4
        y = bottom + high * value / scale
        pdf.drawCentredString(x, bottom - 20, str(10 * (index + 1)))
        points.append((x, y))
    pdf.setStrokeColorRGB(0.04, 0.35, 0.6)
    pdf.setFillColorRGB(0.04, 0.35, 0.6)
    pdf.setLineWidth(2)
    for point, following in zip(points, points[1:]):
        pdf.line(*point, *following)
    for point in points:
        pdf.circle(*point, 3, stroke=0, fill=1)
    pdf.drawString(left, 355, "Série A / Series A — 20 °C, eau / water")
    pdf.showPage()
    pdf.save()
