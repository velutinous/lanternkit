# Models and libraries

## Models

| Model | Used for | Licence | Download | Source |
|---|---|---|---|---|
| PP-OCRv6 small (ONNX) | Reading text in images | Apache-2.0 | Inside the `rapidocr` package, 31 MB | PyPI |
| spaCy en_core_web_sm 3.8.0 | Names of people | MIT | 12.7 MB | conda-forge |
| all-MiniLM-L6-v2 (ONNX) | Matching by meaning | Apache-2.0 | 83 MB | Chroma's file host |

Downloads are checked against a SHA-256 written in `src/lanternkit/models/__init__.py`.

## Libraries

NumPy, SciPy (BSD-3-Clause), Pillow (MIT-CMU), OpenCV (Apache-2.0), ONNX Runtime (MIT), RapidOCR (Apache-2.0), pypdfium2 (Apache-2.0 or BSD-3-Clause, with PDFium inside), tokenizers (Apache-2.0), spaCy (MIT), python-zstandard (BSD-3-Clause), openpyxl (MIT), PyAV (BSD-3-Clause), PocketSphinx (BSD-2-Clause, with its US English model inside the package, 38 MB), MCP Python SDK (MIT), jsonschema (MIT), keyring (MIT).

Only with `.[cloud]`: the OpenAI, Anthropic and Google Gen AI libraries (all Apache-2.0).

PyAV's published wheels include FFmpeg libraries with x264. Those parts are under the GPL, which matters if you redistribute them in a bundled app. Installing from PyPI doesn't change LanternKit's own licence.

The speech in CaptionMend's examples was made with eSpeak NG (GPL-3.0) by `scripts/make_speech.py`. LanternKit doesn't include or need eSpeak NG.

The Atkinson Hyperlegible font is under the SIL Open Font License 1.1.
