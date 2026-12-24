# Contributing

1. `pip install -e . pytest ruff`, then `lanternkit models fetch`.
2. A tool is one file in `src/lanternkit/tools/` that implements `Tool` from `core/tool.py`. Add it to `registry.py` only when its demo runs.
3. Every tool needs a synthetic sample, an acceptance test, negative tests, a non-AI baseline, and held-out examples in `bench`.
4. If a held-out example leads you to change the code, keep it as a regression test and write a new one. Report both.
5. Use invented people, companies and keys only. Reserved ranges such as `example.com` and `555-01xx` are safe.
6. Run `ruff check .` and `pytest` before opening a pull request.
