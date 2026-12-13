# Awfice

Awfice is a small office suite that runs in the browser. It has three apps:

| App | Like | What it does |
| --- | --- | --- |
| **Awford** | Word | Documents and letters: fonts, paragraph styles, lists, tables, pictures, links, find & replace, page size and margins |
| **Awfxel** | Excel | Spreadsheets: 100+ formulas, multiple sheets, fill handle, copy/paste, sorting, charts, CSV |
| **AwferPoint** | PowerPoint | Presentations: layouts, themes, text boxes, shapes, pictures, speaker notes, transitions and a full-screen slide show |

There is no build step and nothing to install. Open `index.html` in a browser.

```sh
# from the repository root
open Awfice/index.html            # macOS
xdg-open Awfice/index.html        # Linux
start Awfice\index.html           # Windows
```

Or serve the folder if you prefer a local URL: `python3 -m http.server -d Awfice 8000`, then visit http://localhost:8000.

## Using it

- **Home** lists your recent files and offers templates for each app (blank, letter, meeting notes, budget, sales tracker, pitch deck, project update). The first run adds three sample files so there's something to explore.
- **Saving is automatic.** Files live in your browser's local storage. Use **File → Download** in any app to keep a copy elsewhere.
- **Opening files:** drag a file onto the home screen, or use *Open from your computer* (home screen or any app's File menu). Awfice opens Word `.docx` and Excel `.xlsx` files, plus `.awfd`, `.awfx`, `.awfp`, `.html`, `.txt`, `.md`, `.csv` and `.tsv`.

### Opening Word and Excel files

Everything happens in the browser; nothing is uploaded anywhere.

- **Word (`.docx`, `.docm`, `.dotx`) → Awford.** Kept: headings and the Title, Quote and Code styles; bold, italic, underline, strikethrough, colours, highlights, fonts, sizes, superscript and subscript; bulleted and numbered lists, including nested ones; tables with merged cells and shading; links; pictures; page breaks; footnotes and endnotes (as numbered notes at the end); paper size, orientation and margins. Tracked changes are shown as accepted.
- **Excel (`.xlsx`, `.xlsm`, `.xltx`) → Awfxel.** Kept: every sheet; values, dates and times; formulas, which keep calculating; named ranges (rewritten as the cells they point to); number formats including currency symbols and percentages; bold, italic, colours, fills, borders, alignment, wrapping and column widths.
- **What isn't brought over** is listed in a note when the file opens: for example comments, headers and footers, charts, merged cells (their text stays in the top-left cell), and pictures in formats browsers can't show such as `.emf`. A formula that uses something Awfxel doesn't have yet (like `CONVERT`, whole-column references or table references) keeps the value Excel last calculated.
- **Older formats:** binary `.doc` and `.xls` files, and password-protected files, can't be read. Awfice explains how to re-save them as `.docx` or `.xlsx`. A `.doc` or `.xls` that is really a web page (as some apps produce, including Awford's own `.doc` download) opens normally.

### Awford

- Home tab: font, size, bold/italic/underline/strikethrough, sub/superscript, text colour, highlight, lists, indent, alignment, line spacing, and styles (Normal, Title, Heading 1–3, Quote, Code).
- Insert tab: tables (with a grid picker and row/column tools), pictures (click one to resize or wrap it), links, page breaks, lines, date & time, symbols.
- Layout tab: Letter, A4 or Legal paper; portrait or landscape; margins; the document's default font.
- Downloads: `.awfd`, Word-compatible `.doc`, `.html`, `.txt`. Print or save as PDF from the File menu.
- Shortcuts: `Ctrl+B/I/U`, `Ctrl+F` find, `Ctrl+H` replace, `Ctrl+K` link, `Ctrl+E/L/R/J` alignment, `Ctrl+Alt+1..3` headings, `Ctrl+Shift+>`/`<` font size, `Tab` in a table moves to the next cell.

### Awfxel

- Type a value, or a formula starting with `=`. While writing a formula, click cells to insert references; referenced ranges are outlined in colour.
- References: `A1`, `$A$1`, `A1:C10`, `Sheet2!B4`, `'My sheet'!A1:A5`.
- Functions include `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `IF`, `IFS`, `IFERROR`, `AND`, `OR`, `SUMIF(S)`, `COUNTIF(S)`, `AVERAGEIF(S)`, `VLOOKUP`, `HLOOKUP`, `XLOOKUP`, `INDEX`, `MATCH`, `ROUND`, `TEXT`, `CONCAT`, `TEXTJOIN`, `LEFT`, `MID`, `SUBSTITUTE`, `DATE`, `TODAY`, `NOW`, `PMT`, `NPV` and more. **Formulas → Insert function** lists them all.
- Errors work like you'd expect: `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#N/A`, `#NUM!`, and `#CIRC!` for circular references.
- Drag the fill handle (the square at the corner of the selection) to copy formulas or continue a series (`1, 2, 3…`, `Jan, Feb…`, `Item 1, Item 2…`). `Ctrl+D` / `Ctrl+R` fill down / right.
- Copy and paste keep formulas relative; inserting or deleting rows and columns updates every reference.
- Charts: select a range with labels and pick Column, Bar, Line or Pie from the Insert tab. Charts update when the numbers change.
- The status bar shows the average, count and sum of the selection.

### AwferPoint

- New slides come with layouts (title, title and content, two content, section header, title only, blank). Change a slide's layout from the Home tab.
- Double-click a box to edit its text, or select it and start typing. Drag to move (it snaps to the slide's centre and edges), use the handles to resize, and arrow keys to nudge.
- Design tab: six themes (Paper, Midnight, Citrus, Forest, Blueprint, Mono), slide backgrounds, 16:9 or 4:3.
- Present with **F5** (from the start) or **Shift+F5** (from the current slide). In the show: arrows/space/click to move, `S` for speaker notes, `B`/`W` for a black/white screen, `Esc` to end.
- Downloads: `.awfp`, or a self-contained `.html` page that plays the slide show anywhere.

## Project layout

```
Awfice/
  index.html          entry point
  css/awfice.css      shared tokens, app frame, ribbon, menus, dialogs, home screen
  css/awford.css      word processor
  css/awfxel.css      spreadsheet
  css/awferpoint.css  presentations
  js/core.js          DOM helpers, icons, storage, dialogs, menus, ribbon, router
  js/home.js          home screen and file import
  js/formula.js       Awfxel formula engine (no DOM; also runs in Node)
  js/zip.js           ZIP reader with its own DEFLATE decoder (also runs in Node)
  js/ooxml.js         .docx → Awford and .xlsx → Awfxel converters
  js/awford.js        Awford
  js/awfxel.js        Awfxel
  js/awferpoint.js    AwferPoint
  tests/formula.test.js  unit tests for the formula engine
  tests/zip.test.js      unit tests for the ZIP reader and decoder
  tests/e2e.test.js      browser tests (needs Playwright)
  tests/import.test.js   browser tests for opening .docx and .xlsx files (needs Playwright)
  tests/fixtures/        sample Word and Excel files, and the script that builds them
```

Everything is plain JavaScript with no dependencies. The only network request is an optional Google Font for headings; Awfice works offline without it.

## Tests

```sh
node Awfice/tests/formula.test.js   # formula engine, no dependencies
node Awfice/tests/zip.test.js       # ZIP reader and DEFLATE decoder, no dependencies
node Awfice/tests/e2e.test.js       # drives all three apps in Chromium (requires Playwright)
node Awfice/tests/import.test.js    # opens the Word and Excel fixtures in Chromium (requires Playwright)
```

The fixtures in `tests/fixtures/` are committed. To rebuild them you need python-docx, openpyxl, Pillow and LibreOffice:

```sh
python3 Awfice/tests/fixtures/make_fixtures.py
```

## Known limits

- Files are stored per browser. Clearing site data removes them, so download anything important.
- Awford has no true pagination: page boundaries are shown as guide lines, and printing paginates properly.
- Awfxel doesn't support merged cells, whole-column references like `A:A`, or array formulas.
- PowerPoint `.pptx` files can't be opened yet, and Awfice can't save back to `.docx` or `.xlsx` (Awford downloads a Word-compatible `.doc`; Awfxel downloads `.csv`).
- Awfxel draws every cell, so very large imported sheets are trimmed to about 150,000 cells (around 15,000 rows of an 8-column sheet) to stay responsive. The note shown when the file opens says how many rows were kept.
