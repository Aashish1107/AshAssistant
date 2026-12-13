"""Builds the .docx/.xlsx fixtures used by Awfice's import tests.

Needs python-docx, openpyxl, Pillow and LibreOffice (soffice) on PATH.
Run from anywhere:  python3 Awfice/tests/fixtures/make_fixtures.py
The generated files are committed, so the tests don't need these tools.
"""
import datetime as dt
import io
import os
import shutil
import subprocess
import tempfile
import zipfile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import Color
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))


def add_hyperlink(paragraph, text, url):
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    style = OxmlElement("w:rStyle")
    style.set(qn("w:val"), "Hyperlink")
    rpr.append(style)
    run.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def shade(cell, fill):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def make_docx(path):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Inches(0.5)

    doc.add_paragraph("Quarterly report", style="Title")
    doc.add_heading("Summary", level=1)
    p = doc.add_paragraph("Sales grew ")
    p.add_run("twelve percent").bold = True
    p.add_run(" in the ")
    p.add_run("third quarter").italic = True
    p.add_run(", led by ")
    u = p.add_run("the north region")
    u.underline = True
    p.add_run(". ")
    red = p.add_run("Costs rose too.")
    red.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    p.add_run(" ")
    hl = p.add_run("Review by Friday")
    hl.font.highlight_color = WD_COLOR_INDEX.YELLOW
    p.add_run(" E=mc")
    sup = p.add_run("2")
    sup.font.superscript = True
    big = doc.add_paragraph().add_run("Big mono text")
    big.font.size = Pt(16)
    big.font.name = "Courier New"
    centered = doc.add_paragraph("A centred line")
    centered.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph("First bullet", style="List Bullet")
    doc.add_paragraph("Second bullet", style="List Bullet")
    doc.add_paragraph("Nested bullet", style="List Bullet 2")
    doc.add_paragraph("Step one", style="List Number")
    doc.add_paragraph("Step two", style="List Number")
    doc.add_paragraph("Numbers beat adjectives.", style="Quote")

    table = doc.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    for i, h in enumerate(["Region", "Q3", "Q4"]):
        table.cell(0, i).text = h
        table.cell(0, i).paragraphs[0].runs[0].bold = True
        shade(table.cell(0, i), "D9E2F3")
    table.cell(1, 0).text = "North"
    table.cell(1, 1).text = "120"
    table.cell(1, 2).text = "135"
    merged = table.cell(2, 0).merge(table.cell(2, 1))
    merged.text = "Total (merged)"
    table.cell(2, 2).text = "255"

    p = doc.add_paragraph("Read more on the ")
    add_hyperlink(p, "project site", "https://example.com/report")
    p.add_run(".")

    img = Image.new("RGB", (240, 120), (47, 91, 211))
    ImageDraw.Draw(img).rectangle([20, 20, 220, 100], fill=(240, 130, 70))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    doc.add_picture(buf, width=Inches(2))

    doc.add_page_break()
    doc.add_heading("Next steps", level=2)
    p = doc.add_paragraph("Owner:\tPriya")
    p.add_run().add_break()
    p.add_run("Due: 15 January")
    doc.save(path)


FODT_FOOTNOTES = """<?xml version="1.0" encoding="UTF-8"?>
<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
  xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
  xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
  office:version="1.2" office:mimetype="application/vnd.oasis.opendocument.text">
 <office:automatic-styles>
  <style:style style:name="B" style:family="text"><style:text-properties fo:font-weight="bold"/></style:style>
 </office:automatic-styles>
 <office:body><office:text>
  <text:h text:outline-level="1">Field notes</text:h>
  <text:p>Water boils at 100 degrees<text:note text:id="ftn1" text:note-class="footnote"><text:note-citation>1</text:note-citation><text:note-body><text:p>At sea level.</text:p></text:note-body></text:note> and freezes at <text:span text:style-name="B">zero</text:span><text:note text:id="ftn2" text:note-class="footnote"><text:note-citation>2</text:note-citation><text:note-body><text:p>Also at sea level.</text:p></text:note-body></text:note>.</text:p>
  <text:list><text:list-item><text:p>Outer item</text:p><text:list><text:list-item><text:p>Inner item</text:p></text:list-item></text:list></text:list-item><text:list-item><text:p>Second outer item</text:p></text:list-item></text:list>
 </office:text></office:body>
</office:document>
"""


def make_xlsx(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Team budget"
    ws["A1"].font = Font(size=16, bold=True, color="1F4E79")
    ws.merge_cells("A1:D1")
    head = ["Item", "Cost", "Qty", "Total"]
    for i, h in enumerate(head, start=1):
        c = ws.cell(row=3, column=i, value=h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=Color(theme=4))
        c.alignment = Alignment(horizontal="center")
        c.border = Border(bottom=Side(style="thin"))
    rows = [("Laptops", 1200, 3), ("Monitors", 300, 5), ("Chairs", 150, 8)]
    for r, (name, cost, qty) in enumerate(rows, start=4):
        ws.cell(row=r, column=1, value=name)
        ws.cell(row=r, column=2, value=cost).number_format = '"$"#,##0.00'
        ws.cell(row=r, column=3, value=qty)
        ws.cell(row=r, column=4, value=f"=B{r}*C{r}").number_format = '"$"#,##0.00'
    ws["A8"] = "Total"
    ws["A8"].font = Font(bold=True)
    ws["D8"] = "=SUM(D4:D6)"
    ws["D8"].number_format = '"$"#,##0.00'
    ws["D8"].font = Font(bold=True)
    ws["A9"] = "Average cost"
    ws["D9"] = "=AVERAGE(B4:B6)"
    ws["A10"] = "Over 5000?"
    ws["D10"] = '=IF(D8>5000,"Yes","No")'
    ws["A11"] = "Share of laptops"
    ws["D11"] = "=D4/D8"
    ws["D11"].number_format = "0.0%"
    ws["A12"] = "Lookup chairs"
    ws["D12"] = '=VLOOKUP("Chairs",A4:D6,4,FALSE)'
    ws["A13"] = "Whole column sum"
    ws["D13"] = "=SUM(C:C)"
    ws["A14"] = "Unit conversion"
    ws["D14"] = '=CONVERT(1,"km","m")'
    ws["A15"] = "From other sheet"
    ws["D15"] = "='Data Sheet'!B2*2"
    ws["A16"] = "Divide by zero"
    ws["D16"] = "=1/0"
    ws["A17"] = "Start date"
    ws["D17"] = dt.date(2026, 3, 14)
    ws["D17"].number_format = "yyyy-mm-dd"
    ws["A18"] = "Meeting time"
    ws["D18"] = dt.time(14, 30)
    ws["D18"].number_format = "h:mm AM/PM"
    ws["A19"] = "Zip code (text)"
    ws["D19"] = "00123"
    ws["A20"] = "In euros"
    ws["D20"] = 1234.5
    ws["D20"].number_format = "#,##0.00 [$€-x-euro1]"
    ws["A21"] = "Approved"
    ws["D21"] = True
    ws["A22"] = "Long note"
    ws["D22"] = "This sentence is long enough to wrap inside its cell."
    ws["D22"].alignment = Alignment(wrap_text=True)
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["D"].width = 18

    data = wb.create_sheet("Data Sheet")
    data["A1"], data["B1"] = "Key", "Value"
    data["A2"], data["B2"] = "Base", 21
    data["A3"], data["B3"] = "Rate", 0.075
    data["B3"].number_format = "0.0%"
    wb.save(path)


# A hand-written workbook with structures Excel produces but the libraries
# above don't: shared formulas, inline and rich strings, cached results,
# 1904 dates, indexed and tinted theme colours, and an external chart part.
EDGE_FILES = {
    "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>""",
    "_rels/.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>""",
    "xl/workbook.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><workbookPr date1904="1"/><sheets><sheet name="Edge &amp; cases" sheetId="1" r:id="rId1"/></sheets><definedNames><definedName name="_xlnm.Print_Area" localSheetId="0">'Edge &amp; cases'!$A$1:$C$7</definedName><definedName name="Rate">'Edge &amp; cases'!$A$4</definedName><definedName name="Bonus" localSheetId="0">5</definedName><definedName name="Dynamic">OFFSET($A$1,0,0)</definedName></definedNames></workbook>""",
    "xl/_rels/workbook.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/><Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/></Relationships>""",
    "xl/sharedStrings.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3"><si><t>Value</t></si><si><r><rPr><b/></rPr><t>Rich </t></r><r><t xml:space="preserve">text</t></r><rPh><t>ignored</t></rPh></si><si><t>=not a formula</t></si></sst>""",
    "xl/styles.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1"><numFmt numFmtId="164" formatCode="d\\ mmm\\ yyyy"/></numFmts><fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color indexed="10"/><name val="Calibri"/></font><font><i/><sz val="22"/><color theme="4" tint="-0.249977111117893"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor theme="4" tint="0.79998168889431442"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/></border></borders><cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" applyFont="1"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" applyNumberFormat="1"/><xf numFmtId="0" fontId="2" fillId="2" borderId="0" applyFont="1" applyFill="1"/><xf numFmtId="10" fontId="0" fillId="0" borderId="0"/></cellXfs></styleSheet>""",
    "xl/theme/theme1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office"><a:themeElements><a:clrScheme name="Office"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:srgbClr val="44546A"/></a:dk2><a:lt2><a:srgbClr val="E7E6E6"/></a:lt2><a:accent1><a:srgbClr val="4472C4"/></a:accent1><a:accent2><a:srgbClr val="ED7D31"/></a:accent2><a:accent3><a:srgbClr val="A5A5A5"/></a:accent3><a:accent4><a:srgbClr val="FFC000"/></a:accent4><a:accent5><a:srgbClr val="5B9BD5"/></a:accent5><a:accent6><a:srgbClr val="70AD47"/></a:accent6><a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme></a:themeElements></a:theme>""",
    "xl/worksheets/sheet1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheetFormatPr defaultRowHeight="15"/><cols><col min="2" max="3" width="12.7109375" customWidth="1"/></cols><sheetData>
<row r="1"><c r="A1" t="s" s="1"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>
<row r="2"><c r="A2"><v>1</v></c><c r="B2"><f t="shared" ref="B2:B4" si="0">A2*10</f><v>10</v></c><c r="C2"><f>_xlfn.XLOOKUP(3,A2:A4,B2:B4)</f><v>30</v></c></row>
<row r="3"><c r="A3"><v>2</v></c><c r="B3"><f t="shared" si="0"/><v>20</v></c><c r="C3" t="str"><f>A3&amp;"x"</f><v>2x</v></c></row>
<row r="4"><c r="A4"><v>3</v></c><c r="B4"><f t="shared" si="0"/><v>30</v></c><c r="C4" t="e"><f>NA()</f><v>#N/A</v></c></row>
<row r="5"><c r="A5" t="inlineStr"><is><t>Inline</t></is></c><c r="B5" s="2"><v>45000</v></c><c r="C5" t="b"><v>1</v></c></row>
<row r="6"><c r="A6" s="3" t="inlineStr"><is><t>Tinted</t></is></c><c r="B6" s="4"><v>0.1234</v></c><c r="C6"><f>Table1[Total]</f><v>99</v></c></row>
<row r="7"><c s="1" t="inlineStr"><is><t>No r attribute</t></is></c><c><v>7</v></c></row>
<row r="8"><c r="A8"><f>Rate*Bonus</f><v>15</v></c><c r="B8"><f>Dynamic+1</f><v>2</v></c></row>
</sheetData><mergeCells count="1"><mergeCell ref="A9:B9"/></mergeCells><drawing r:id="rId1"/></worksheet>""",
    "xl/worksheets/_rels/sheet1.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/></Relationships>""",
    "xl/drawings/drawing1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"/>""",
}


def make_edge_xlsx(path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in EDGE_FILES.items():
            z.writestr(name, body)


def soffice_convert(src, fmt, outdir):
    subprocess.run(["soffice", "--headless", "--convert-to", fmt, "--outdir", outdir, src],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)


def main():
    make_docx(os.path.join(HERE, "sample.docx"))
    make_xlsx(os.path.join(HERE, "openpyxl.xlsx"))
    make_edge_xlsx(os.path.join(HERE, "edge.xlsx"))
    with tempfile.TemporaryDirectory() as tmp:
        # LibreOffice re-saves: a second writer, with cached formula results.
        shutil.copy(os.path.join(HERE, "sample.docx"), os.path.join(tmp, "libre.docx"))
        out = os.path.join(tmp, "out")
        os.mkdir(out)
        soffice_convert(os.path.join(tmp, "libre.docx"), 'docx:MS Word 2007 XML', out)
        shutil.copy(os.path.join(out, "libre.docx"), os.path.join(HERE, "libre.docx"))
        with open(os.path.join(tmp, "footnotes.fodt"), "w", encoding="utf-8") as f:
            f.write(FODT_FOOTNOTES)
        soffice_convert(os.path.join(tmp, "footnotes.fodt"), 'docx:MS Word 2007 XML', out)
        shutil.copy(os.path.join(out, "footnotes.docx"), os.path.join(HERE, "footnotes.docx"))
        shutil.copy(os.path.join(HERE, "openpyxl.xlsx"), os.path.join(tmp, "budget.xlsx"))
        soffice_convert(os.path.join(tmp, "budget.xlsx"), 'xlsx:Calc MS Excel 2007 XML', out)
        shutil.copy(os.path.join(out, "budget.xlsx"), os.path.join(HERE, "budget.xlsx"))
    os.remove(os.path.join(HERE, "openpyxl.xlsx"))
    for name in sorted(os.listdir(HERE)):
        if name.endswith((".docx", ".xlsx")):
            print(f"{name:16} {os.path.getsize(os.path.join(HERE, name)):>7} bytes")


if __name__ == "__main__":
    main()
