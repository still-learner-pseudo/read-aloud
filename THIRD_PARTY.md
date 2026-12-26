# Third-party software

The source code in this repository is licensed under [Apache 2.0](LICENSE). It uses these packages, which are installed separately and keep their own licences:

| Package | Licence |
| --- | --- |
| [Piper](https://github.com/OHF-Voice/piper1-gpl), with espeak-ng | GPL-3.0-or-later |
| [PySide6 and Qt](https://doc.qt.io/qtforpython-6/) | LGPL-3.0, GPL-2.0 or GPL-3.0 |
| [pypdfium2 and PDFium](https://github.com/pypdfium2-team/pypdfium2) | BSD-3-Clause, Apache-2.0 and others |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | MIT |
| [ONNX](https://github.com/onnx/onnx) | Apache-2.0 |
| [NumPy](https://github.com/numpy/numpy) | BSD-3-Clause and others |
| [Mammoth](https://github.com/mwilliamson/python-mammoth) | BSD-2-Clause |
| [striprtf](https://github.com/joshy/striprtf) | BSD-3-Clause |
| [Python-Markdown](https://github.com/Python-Markdown/markdown) | BSD-3-Clause |
| [certifi](https://github.com/certifi/python-certifi) | MPL-2.0 |

## Ready-made programs

The programs for Windows, macOS and Linux on the releases page contain Piper, so each program as a whole is distributed under the [GPL-3.0](packaging/GPL-3.0.txt). Their complete source is this repository at the matching version tag, together with the packages above.

If you want to share a changed program under other terms, leave Piper out. The voices of the operating system do not need it, but the code that estimates word timing uses its pronunciation tables and would need a replacement.

## The Android app

The app does not contain Piper or Qt. It contains PDFium, Mammoth, striprtf and Python-Markdown from the table above, and:

| Package | Licence |
| --- | --- |
| [Python](https://www.python.org) | PSF-2.0 |
| [Chaquopy](https://github.com/chaquo/chaquopy) | MIT |
| [Kotlin](https://github.com/JetBrains/kotlin) and [AndroidX](https://github.com/androidx/androidx) | Apache-2.0 |

## Voices

Downloaded voices come from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices). Each has a licence of its own, linked in the window that asks before the download. Some do not allow commercial use.
