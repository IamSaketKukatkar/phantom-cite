# Setting up Phantom Cite

Everything you need to run the project on your own machine. Most people only need steps 1 to 4; the rest is optional.

## 1. Requirements

- **Python 3.11 or newer** (3.11, 3.12 and 3.13 are tested in CI). Check with `python3 --version`.
- **Git**, to clone the repository.
- No API keys, accounts or database server are needed. Storage is a local SQLite file created automatically.

## 2. Get the code

```bash
git clone https://github.com/IamSaketKukatkar/phantom-cite.git
cd phantom-cite
```

## 3. Create a virtual environment and install

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
```

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
```

Use `pip install -e ".[dev]"` instead if you also want to run the tests and linter.

## 4. Run it

```bash
python -m phantomcite serve
```

Open **http://127.0.0.1:8103** in your browser. Click **Try the sample essay**, then **Check references**. Expand any row to see the field-by-field differences.

Offline demo mode, handy for interviews or bad Wi-Fi:

```bash
python -m phantomcite serve --demo
```

`--demo` makes the UI default to the offline demo, answered from recorded lookups.

Other options: `--port 9000` to use a different port, `--host 0.0.0.0` to reach it from another device on your network.

The page follows your system's light or dark setting. Use the toggle in the top right to pick Light, Dark or System; the choice is remembered.

## 5. Command line (optional)

```bash
python -m phantomcite check sample --demo                  # the sample essay, offline
python -m phantomcite check refs.txt --json               # your own reference list
python -m phantomcite check paper.pdf --apa fixed.txt --csv report.csv
python -m phantomcite record-fixture                      # re-record demo data (needs internet)
```

## 6. Network use

Live mode calls Crossref, OpenAlex and doi.org (free). Results are cached for 30 days. If OpenAlex says the daily limit is reached, set `OPENALEX_API_KEY` or use the offline demo.

## 7. Optional: connect a language model

Not required. The LLM-assisted parsing re-parses messy reference entries that the rule-based parser could not split cleanly. Verdicts always come from Crossref and OpenAlex, never from the model. It works with any OpenAI-compatible chat-completions endpoint, hosted or local. Set three environment variables before starting the server:

Hosted provider (example):

```bash
export PHANTOMCITE_LLM_BASE_URL=https://api.openai.com/v1
export PHANTOMCITE_LLM_API_KEY=your-key-here
export PHANTOMCITE_LLM_MODEL=gpt-4o-mini
python -m phantomcite serve
```

Free local model with [Ollama](https://ollama.com):

```bash
ollama pull llama3.1
ollama serve   # if it is not already running
export PHANTOMCITE_LLM_BASE_URL=http://localhost:11434/v1
export PHANTOMCITE_LLM_API_KEY=ollama
export PHANTOMCITE_LLM_MODEL=llama3.1
python -m phantomcite serve
```

On Windows PowerShell use `$env:NAME = "value"` instead of `export NAME=value`. Keys are read from the environment only and never written to disk or the cache.

## 8. All environment variables

| Variable | What it does |
|---|---|
| `PHANTOMCITE_LLM_BASE_URL` | Base URL of an OpenAI-compatible API (optional). |
| `PHANTOMCITE_LLM_API_KEY` | API key for that endpoint (optional). |
| `PHANTOMCITE_LLM_MODEL` | Model name to use (optional). |
| `OPENALEX_API_KEY` | Optional free OpenAlex key. Without it, the shared anonymous daily limit applies and heavy use can hit it. |
| `PHANTOMCITE_CACHE` | Path of the lookup cache (default `~/.cache/phantomcite/cache.sqlite3`). |

## 9. Run the tests

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```

The tests never touch the network: HTTP calls are mocked or replayed from recorded fixtures.

## Troubleshooting

- **`Address already in use`**: another program is on port 8103. Run with `--port 9000`, or find it with `lsof -i :8103` (macOS/Linux).
- **`requires a different Python`** or syntax errors on install: your Python is older than 3.11. Install 3.12 from python.org or with `brew install python@3.12`, then recreate the venv.
- **`ModuleNotFoundError: No module named 'phantomcite'`** or an import error: activate the venv (`source .venv/bin/activate`) and run commands from inside the project folder.
- **Page looks unstyled or old after an update**: hard-refresh the browser (Cmd+Shift+R / Ctrl+F5).
