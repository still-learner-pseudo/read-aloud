<p align="center">
  <img src="packaging/icon.svg" alt="Read Aloud logo" width="112">
</p>

<h1 align="center">Read Aloud</h1>

<p align="center">
  Opens a PDF or document, reads it out loud, and highlights each word as it is spoken.<br>
  Runs on Windows, macOS, Linux and Android.
</p>

<p align="center">
  <a href="https://github.com/still-learner-pseudo/read-aloud/actions/workflows/tests.yml"><img src="https://github.com/still-learner-pseudo/read-aloud/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="https://github.com/still-learner-pseudo/read-aloud/releases/latest"><img src="https://img.shields.io/github/v/release/still-learner-pseudo/read-aloud" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-Apache_2.0-blue" alt="Licence: Apache 2.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+"></a>
</p>

<p align="center">
  <a href="#features">Features</a> · <a href="#on-android">On Android</a> · <a href="#install">Install</a> · <a href="#use">Use</a> · <a href="#how-it-works">How it works</a> · <a href="#contribute">Contribute</a> · <a href="#licence">Licence</a>
</p>

![Read Aloud showing a two-column page with the spoken word highlighted](docs/wide.png)

## Features

- **Reads in the right order.** Columns, headings and text flowing around boxes are followed the way a person would read them. A box such as "Did you know?" that interrupts a paragraph is read after that paragraph ends. Sentences that run over a page break are read as one.
- **Keeps the spoken line in the middle** of the window, so the page moves and your eyes do not. Scroll away and it waits a moment before following again.
- **Starts where you click.** Click or tap any word.
- **Changes speed while reading**, from 1× to 4×, without changing the pitch.
- **Skips headers and footers.** Repeated ones are found for you. Drag the dotted lines, click on the page, or type a percentage for top and bottom separately.
- **Leaves out what is tiresome to hear:** text inside figures, tables, program code, contents lists, bibliographies and citation numbers. Each has its own switch.
- **Reads a range of pages** if you do not want the whole document.
- **Remembers your place.** Every document opens where you stopped, and you can add bookmarks.
- **Works with your computer's own voices**, and offers over 180 more natural [Piper](https://github.com/OHF-Voice/piper1-gpl) voices. You hear a sample before anything is downloaded. A voice is downloaded once and then works offline.
- **Fits the screen**, whether wide, square or upright, in light and dark mode.

<img src="docs/narrow.png" alt="The same page in a narrow window, with the controls stacked below it" width="260">

Your documents never leave your computer. The internet is only used for voice samples and downloads.

## On Android

<img src="docs/android.png" alt="The Android app reading a page, with the spoken word highlighted" width="260">

The Android app reads pages in the same way, because it uses the same reading engine.

- Tap a word to start there, swipe to turn the page, pinch to zoom, and drag the red handles to skip headers and footers.
- It goes on reading while the screen is off, with controls on the lock screen and on headphones.
- It uses the voices on your phone. **Get more voices** opens Android's own voice installer.
- It has no permission to use the internet, so your documents cannot leave the phone.

It needs Android 8 or newer on a 64-bit ARM phone or tablet, which covers most devices of recent years. The Piper voices of the desktop program are not available on Android.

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
| [`ui/`](src/read_aloud/ui) | The desktop window |
| [`android/`](android) | The Android app: screens and playback in Kotlin, around the same Python engine |

Speech is made once at normal speed and stretched while it plays. That is why a new speed takes effect at once and the highlight stays in step.

## Contribute

Bug reports and changes are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

The code is licensed under [Apache 2.0](LICENSE). The ready-made programs for Windows, macOS and Linux also contain the Piper voice engine, so they are distributed under the GPL-3.0. The Android app does not contain it. Downloaded voices have licences of their own. [THIRD_PARTY.md](THIRD_PARTY.md) has the details.
