# Contributing

## Set up

```sh
git clone https://github.com/still-learner-pseudo/read-aloud
cd read-aloud
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m read_aloud
```

## Before you open a pull request

```sh
ruff check .
ruff format --check .
pytest
```

The tests need no sound card and no internet. GitHub runs them on Windows and Linux. The maintainer runs them on macOS.

- Work on a branch and keep each pull request to one subject.
- Add a test for every bug you fix. `tests/test_layout.py` builds pages from plain text, so most reading-order problems can be reproduced in a few lines.
- `layout.py` must not depend on Qt or PDFium.
- PDFium is not thread safe. Only use `PdfDocument` and `Book` from the main thread.

## Reporting a page that is read wrongly

Please attach the page if you are allowed to share it. If not, a description of its columns, boxes and pictures helps too.

## Licence of contributions

By contributing, you agree that your work is licensed under [Apache 2.0](LICENSE).
