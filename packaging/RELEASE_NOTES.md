UsefulText turns photos of document pages (and PDFs) into text and markdown, entirely on
your machine. Nothing is uploaded; the OCR engine and its models are inside the app.

**Install**

- **macOS**: download the zip for your Mac (`macos-arm64` for Apple Silicon, `macos-x64` for
  Intel), unzip, and drag UsefulText to Applications. The first time, macOS says the app
  "cannot be opened because the developer cannot be verified" — it is not signed with an
  Apple developer certificate. **Right-click (or Control-click) the app and choose Open**,
  then Open again in the dialog; after that it opens normally. (If that is refused: open
  System Settings → Privacy & Security and choose "Open Anyway", or in Terminal run
  `xattr -d com.apple.quarantine /Applications/UsefulText.app`.)
- **Windows**: run `UsefulText-windows-x64-setup.exe`. It installs for your user only (no
  administrator needed). SmartScreen may ask "More info → Run anyway" the first time. The
  app opens in your browser; close the tab and the app exits by itself a couple of minutes
  later, once nothing is being read.
- **Linux**: unpack the tarball anywhere and run `UsefulText/UsefulText`. With WebKitGTK and
  PyGObject installed it opens in its own window; otherwise in your browser.

On first start the app asks where your library folder should live; every document you
read becomes a folder there with its photos, its text and your corrections. Settings and
the log (`app.log`) are in your user's app-data folder.

**Licence**

UsefulText's own code is under the MIT licence. These downloads also contain PyMuPDF (AGPL-3.0)
and x265 (GPL-2.0 or later), so each download as a whole is offered under the
[AGPL-3.0](https://github.com/tuoa-tools/usefultext/blob/main/packaging/licences/AGPL-3.0.txt).
You may use, change and share them for any purpose; if you pass one on, keep the same licence and
offer the source code. The documents you make are not affected. The licences of everything inside,
with links to the source code, are in the app under Help.

**What's in this release**

v0.4.2: long documents. On a 469-page test document:

- **Saving a correction** takes a quarter of a second, not three, and the app keeps answering
  while it saves. Before, it could stop responding for many seconds at a time.
- **Reading** takes 7 minutes, not 42: pages no longer get slower as the document grows.
- **The document screen** answers in half a second, not five.

Nothing changes in how pages are read, and documents you have already read open as they are.

v0.4.1: the licences of everything inside the app are now included, and the downloads are
labelled correctly. It also brings everything from v0.4.0, which was never published as a download:

- **PDFs are read from their own text** where they have it, instead of by OCR.
- **Tables in PDFs are read row by row**, so columns no longer run together. Scanned tables with
  gridlines are read cell by cell.
- **Alt text for InDesign (.csv)**: a new export with one row per page, for a script that adds it
  to placed PDF pages.
- **Redactions**: solid black bars read as "[redacted]", and text left in a PDF underneath one is
  never transcribed.
- Pages worth comparing with the original say why.
- Fixed: the app's window could open blank (since v0.3.1). An error now shows a message instead.
- Dates at the top of letters are no longer taken for page numbers.

PDFs you have already read keep their old text until you choose "Read again". Corrections on
those pages may no longer match; they are kept and listed. To keep the old way of reading PDFs,
choose "Read every page as a picture" in Settings.
