# Testing

`make test` builds an image (Python 3.12, pinned by its digest) and runs everything in it with no network:

| Step | What |
|---|---|
| `ruff format --check`, `ruff check` | format and lint |
| `mypy` | types, strict, of the SDK, its tests and its examples |
| `pytest --cov` | all tests, and every line and branch of the SDK covered |

| Tests | What they check |
|---|---|
| `test_golden.py` | every recording, reply and damaged file of `fixtures/` gives its golden texts and data |
| `test_flows.py` | the flows: what is asked for, waited and given, by the blocking and by the asyncio client; and calls on recordings, by `Replay` and by `Yard` |
| `test_docs.py`, `test_examples.py` | every code block of the README and the tutorials, and every example, against the fake unit |
| `test_text.py`, `test_times.py`, `test_sse.py`, `test_inputs.py` | the small vectors: numbers, words, times, event streams, and what is checked or cut before anything is sent |
| `test_notebook.py` | the notebook's own code, without matplotlib: what its maps keep apart, and its titles before there is data |
| the others | one part of the SDK each |

The fixtures are made by the maintainers' tools (not published) and copied here. `MANIFEST.json` lists each file with its
sha256, and a test checks that they are the ones listed.

To run the tests on your own machine: `pip install -r requirements-test.txt`, then `make check`.

To see what the code blocks of the pages print, and to write it into them: `UPDATE_DOCS=1 pytest tests/test_docs.py`.

`python tools/parity.py describe <recording>` prints everything a recording says. The other languages have the
same program, and print the same.
