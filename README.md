# Read Aloud

Opens a PDF or document, reads it out loud, and highlights each word as it is spoken. Runs on Windows, macOS and Linux.

[![Tests](https://github.com/still-learner-pseudo/read-aloud/actions/workflows/tests.yml/badge.svg)](https://github.com/still-learner-pseudo/read-aloud/actions/workflows/tests.yml)

![Read Aloud showing a two-column page with the spoken word highlighted](docs/wide.png)

## What it does

- **Reads in the right order.** Columns, headings and text flowing around boxes are followed the way a person would read them. A box such as "Did you know?" that interrupts a paragraph is read after that paragraph ends. Sentences that run over a page break are read as one.
- **Starts where you click.** Click or tap any word.
- **Changes speed while reading**, from 1× to 4×, without changing the pitch.
- **Skips headers and footers.** Repeated ones are found for you. Drag the dotted lines, click on the page, or type a percentage for top and bottom separately.
- **Leaves out what is tiresome to hear:** text inside figures, tables, program code, contents lists, bibliographies and citation numbers. Each has its own switch.
- **Reads a range of pages** if you do not want the whole document.
- **Remembers your place.** Every document opens where you stopped, and you can add bookmarks.
- **Works with your computer's own voices**, and offers over 180 more natural [Piper](https://github.com/OHF-Voice/piper1-gpl) voices. You hear a sample before anything is downloaded. A voice is downloaded once and then works offline.
- **Fits the screen**, whether wide, square or upright, in light and dark mode.

Your documents never leave your computer. The internet is only used for voice samples and downloads.

## Install

### Ready-made programs

Download the file for your system from the [latest release](https://github.com/still-learner-pseudo/read-aloud/releases/latest), unpack it and start **Read Aloud**.

The programs are not signed, so the first start needs an extra step:

- **macOS:** try to open it once, then go to System Settings, Privacy & Security, and choose **Open Anyway**.
- **Windows:** choose **More info**, then **Run anyway**.

### With Python

You need Python 3.10 or newer.

```sh
pip install git+https://github.com/still-learner-pseudo/read-aloud
read-aloud            # or: read-aloud book.pdf
```

On Linux, also install a system voice and the libraries Qt uses. On Debian and Ubuntu:

```sh
sudo apt install espeak-ng libegl1 libpulse0 libva2 libva-drm2 libva-x11-2 \
  libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xkb1
```

## Use

| To do this | Use the window | Or press |
| --- | --- | --- |
| Open a document | **Open**, or drop a file on the window | Ctrl/⌘ + O |
| Play or pause | Round button | Space |
| Start from a word | Click the word | |
| Previous or next sentence | Buttons beside play | ← and → |
| Previous or next page | Arrows, or type a page number | Page Up, Page Down |
| Change speed | Slider | [ and ] |
| Add a bookmark | Ribbon button | Ctrl/⌘ + B |
| Zoom | − and + | Ctrl/⌘ with − + 0, or pinch |

The button at the top right shows the voice, page range, skipping and bookmark options.

### File types

PDF, DOCX, EPUB, TXT, Markdown, HTML, RTF and ODT open directly. DOC, PPT, PPTX and ODP open if [LibreOffice](https://www.libreoffice.org) is installed.

### Good to know

- Scanned pages are pictures without text, so they cannot be read yet ([#7](https://github.com/still-learner-pseudo/read-aloud/issues/7)).
- With Piper voices and on Windows, highlighting follows timing reported by the voice. On macOS and Linux, the system voices do not report it, so it is estimated and can be slightly off.
- Reading order is worked out from the page itself. If a page is read wrongly, please [report it](https://github.com/still-learner-pseudo/read-aloud/issues/new/choose).

## How it works

| Part | Job |
| --- | --- |
| [`pdf.py`](src/read_aloud/pdf.py) | Draws pages and finds words and shapes, using PDFium |
| [`layout.py`](src/read_aloud/layout.py) | Works out reading order, boxes, tables, figures, headers and footers |
| [`formats.py`](src/read_aloud/formats.py) | Turns other file types into PDF |
| [`book.py`](src/read_aloud/book.py) | Turns pages into sentences, joining them across page breaks |
| [`speech/`](src/read_aloud/speech) | Voices, word timing, and speed change without pitch change |
| [`player.py`](src/read_aloud/player.py) | Prepares sentences ahead, plays them and reports each word |
| [`library.py`](src/read_aloud/library.py) | Reading positions, bookmarks and settings for each document |
| [`ui/`](src/read_aloud/ui) | The window |

Speech is made once at normal speed and stretched while it plays. That is why a new speed takes effect at once and the highlight stays in step.

## Contribute

Bug reports and changes are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

[GPL-3.0-or-later](LICENSE), because the program builds on Piper. Each downloadable voice has a licence of its own, linked in the window that asks before the download. Some do not allow commercial use.
