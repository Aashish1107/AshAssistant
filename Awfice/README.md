# Awfice

Awfice is a small office suite that runs in the browser. It has three apps:

| App | Like | What it does |
| --- | --- | --- |
| **Awford** | Word | Documents and letters: fonts, paragraph styles, lists, tables, pictures, links, find & replace, page size and margins |
| **Awfxel** | Excel | Spreadsheets: 100+ formulas, multiple sheets, fill handle, copy/paste, sorting, charts, CSV |
| **AwferPoint** | PowerPoint | Presentations: layouts, themes, text boxes, shapes, pictures, speaker notes, transitions and a full-screen slide show |

Awfice runs two ways:

- **Shared, on your network.** Run `awfice.exe` on one computer. Everyone on the same network opens its address in a browser and works on the same files. One person edits a file at a time; everyone else sees it update as they save. See [Shared mode](#shared-mode-the-awfice-server).
- **Personal, in one browser.** Open `index.html` directly. Files stay in that browser. Nothing to install.

```sh
# personal mode, from the repository root
start Awfice\index.html           # Windows
open Awfice/index.html            # macOS
xdg-open Awfice/index.html        # Linux
```

## Using it

- **Home** lists your recent files and offers templates for each app (blank, letter, meeting notes, budget, sales tracker, pitch deck, project update). The first run adds three sample files so there's something to explore.
- **Saving is automatic.** In shared mode files live on the server; in personal mode, in your browser's local storage. Use **File → Download** in any app to keep a copy elsewhere.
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

## Shared mode: the Awfice server

The server is one program, `awfice.exe`, with the whole app built in. It keeps everyone's files in a SQLite database next to it and needs no other software.

### Start it on Windows

1. Build it (see [Building](#building)), or use a copy someone built for you, and put `awfice.exe` in its own folder, for example `C:\Awfice`.
2. Double-click `awfice.exe`. A window opens showing the addresses, and Awfice opens in your browser:

   ```
   Awfice 0.3.0 is running.

     On this computer:   http://localhost:8080
     On your network:    http://192.168.1.20:8080
                         http://office-pc:8080
     Files are kept in:  C:\Awfice\awfice-data
   ```

3. The first time, Windows Defender Firewall asks whether to allow Awfice. Allow it on **Private networks** so others can connect. (To add the rule yourself, run this in an administrator Command Prompt: `netsh advfirewall firewall add rule name="Awfice" dir=in action=allow protocol=TCP localport=8080 profile=private`.)
4. Give people the **On your network** address. Keep the window open; close it or press Ctrl+C to stop Awfice.

Windows shows a SmartScreen warning the first time you run a program that isn't signed. Choose **More info → Run anyway** if you built it yourself or trust where it came from.

**Start with Windows:** press Win+R, type `shell:startup`, and add a shortcut to `awfice.exe` there. Add ` -open=false` to the end of the shortcut's Target if you don't want a browser tab each time.

**Options** (add them after `awfice.exe` in a shortcut or Command Prompt):

| Option | What it does |
| --- | --- |
| `-addr :9000` | Use another port (default `:8080`). `-addr 127.0.0.1:8080` lets only this computer connect. |
| `-data D:\AwficeData` | Keep the database and pictures somewhere else (default: `awfice-data` next to the program). |
| `-allow-host awfice.office.lan` | Let people use an extra host name to reach Awfice. IP addresses, `localhost` and this computer's name always work. |
| `-open=false` | Don't open a browser when starting. |

### How sharing works

- **One editor at a time.** Opening a file takes the editing lock. Anyone else who opens it sees "Asha is editing" and a view-only copy that updates within about a second of each save. They can **Make a copy** or **Take over editing**. If they take over, anything the first person hadn't saved yet is kept as a copy for them.
- **Locks look after themselves.** A lock is renewed while the editor's tab is open and lapses about a minute after the tab closes or the computer sleeps. When the editor leaves, viewers get a **Start editing** button.
- **Names, not accounts.** Each browser picks a display name on first visit; there is no sign-in yet. Change it from the home screen.
- **Safety nets.**
  - Deleted files go to the **Trash**, where anyone can restore them for 30 days.
  - **Version history** (File menu) keeps the version from before each editing session and one every 5 minutes during long sessions: up to 50 per file. You can open any of them as a copy or restore it.
- **If the server or network drops**, the editor keeps working. Changes are saved as soon as the server is reachable again, and the status shows *Offline, will retry* until then.
- **Pictures** are stored once on the server as files and cached by browsers, so documents stay small and fast. Downloads put the pictures back inside the file.

### Security on a shared network

There's no sign-in, so **anyone who can reach the server can open, edit and delete files**. Run Awfice only on a network you trust, and never forward its port to the internet. Within that, the server:

- refuses requests addressed to unknown host names, which stops other websites from reaching it through your browser (DNS rebinding);
- refuses changes that don't come from Awfice's own pages (a required header and same-origin check);
- serves the app with a strict Content Security Policy;
- serves uploaded pictures so they can never run scripts.

### Backups

Everything is in the data folder: `awfice.db` (all files and versions) and `assets\` (pictures). Stop Awfice and copy the whole folder. Restore by putting the folder back.

### Speed

Measured on a 4-core 2.1 GHz Xeon cloud machine, with the browser and server on the same machine, a 1.2 MB 6,000-row workbook and 31 files. The server used 20 MB of memory. Over a home or office network, add a millisecond or two of network time:

| Operation | Typical |
| --- | --- |
| List files | 1.3 ms |
| Open the 1.2 MB workbook (sent compressed as 0.26 MB) | 4 ms |
| Reopen an unchanged file | under 1 ms |
| Save a typical document | 1.7 ms |
| Save the 1.2 MB workbook | 23 ms |
| A viewer seeing the editor's change | about 1 s after they stop typing, mostly the autosave pause |

## Building

You need [Go](https://go.dev/dl/) 1.26 or newer. The program includes the app files from this folder, so rebuild after changing them.

```bat
rem On Windows, in the Awfice folder:
build.cmd
```

```sh
# From macOS or Linux, building awfice.exe for Windows (and one for this computer) into dist/:
VERSION=0.3.0 ./build.sh
```

While working on the app, run the server straight from the source files, so changes show up on reload without rebuilding:

```sh
go run . -dev . -data ./awfice-data -open=false
```

## Project layout

```
Awfice/
  index.html          entry point
  main.go             the awfice program: flags, start-up, network addresses
  server/             the server: API, SQLite storage, locks, pictures, app files
  build.cmd, build.sh build awfice.exe
  css/awfice.css      shared tokens, app frame, ribbon, menus, dialogs, home screen
  css/awford.css      word processor
  css/awfxel.css      spreadsheet
  css/awferpoint.css  presentations
  js/core.js          DOM helpers, icons, storage, dialogs, menus, ribbon, router
  js/shared.js        shared mode: server storage, locks, live updates, versions, trash
  js/main.js          starts the app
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
  tests/shared.test.js   two people using one server (needs Go and Playwright)
  server/*_test.go       server tests (go test ./...)
  tests/fixtures/        sample Word and Excel files, and the script that builds them
```

The app is plain JavaScript with no dependencies and no build step. The server is Go with one dependency, a pure-Go SQLite driver (`modernc.org/sqlite`), so it builds for Windows from any computer without a C compiler. The only request to the internet is an optional Google Font for headings; Awfice works without it.

## Tests

```sh
node Awfice/tests/formula.test.js   # formula engine, no dependencies
node Awfice/tests/zip.test.js       # ZIP reader and DEFLATE decoder, no dependencies
node Awfice/tests/e2e.test.js       # drives all three apps in Chromium (requires Playwright)
node Awfice/tests/import.test.js    # opens the Word and Excel fixtures in Chromium (requires Playwright)
node Awfice/tests/shared.test.js    # builds the server and has two people share files (requires Go and Playwright)
cd Awfice && go test ./...          # server: API, locks, versions, pictures, security checks
```

The fixtures in `tests/fixtures/` are committed. To rebuild them you need python-docx, openpyxl, Pillow and LibreOffice:

```sh
python3 Awfice/tests/fixtures/make_fixtures.py
```

## Known limits

- Shared mode has no accounts or sign-in yet; see [Security on a shared network](#security-on-a-shared-network). It uses plain HTTP, which is fine on a home or office network but not for the internet.
- One person edits a file at a time; there's no live co-editing.
- In personal mode, files are stored per browser. Clearing site data removes them, so download anything important.
- Awford has no true pagination: page boundaries are shown as guide lines, and printing paginates properly.
- Awfxel doesn't support merged cells, whole-column references like `A:A`, or array formulas.
- PowerPoint `.pptx` files can't be opened yet, and Awfice can't save back to `.docx` or `.xlsx` (Awford downloads a Word-compatible `.doc`; Awfxel downloads `.csv`).
- Awfxel draws every cell, so very large imported sheets are trimmed to about 150,000 cells (around 15,000 rows of an 8-column sheet) to stay responsive. The note shown when the file opens says how many rows were kept.
