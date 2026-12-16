# F1 bot

A Q&A bot for Formula 1, built to learn evals.

## Knowledge base

`knowledge/f1/` holds beginner-friendly docs on F1, in reading order:

| File | What it covers | Type |
| --- | --- | --- |
| `01-start-here.md` | What F1 is, how to watch your first race | Evergreen |
| `02-race-weekend.md` | Practice, qualifying, sprints, the race, points | Evergreen |
| `03-rules.md` | Flags, Safety Car, penalties, how today's cars work | Evergreen |
| `04-history.md` | Eras, records, India in F1 | Evergreen |
| `05-glossary.md` | F1 terms, A to Z | Evergreen |
| `season-2026.md` | Teams, drivers and results of the 2026 season | Season |

Each file starts with front matter (`doc_type`, `season`, `audience`, `last_reviewed`). Ingestion copies it onto every chunk, so the bot can filter by season.

Evergreen docs change only when the rules do. Each new season gets its own `season-YYYY.md`.

These Markdown files are the source of truth. Edit them here, not in the shared Claude Docs.

## Test the bot

```
pip install -r requirements.txt
cp .env.example .env        # add your ANTHROPIC_API_KEY
streamlit run app.py
```

Version 1 puts the whole knowledge base (about 9,000 tokens) in the prompt, with no retrieval. It's the baseline the RAG version has to beat. Every answer, and every thumbs up or down, is logged to `traces/traces.jsonl` with the model, prompt version and docs version.

### Choosing the model

The bot answers with free open-weight models through [OpenRouter](https://openrouter.ai) by default. Free models allow 50 requests a day with no card on file. Claude is available too, but it's paid. Set these secrets:

| Setting | Claude (paid) | Open-weight via OpenRouter (free) |
| --- | --- | --- |
| `F1BOT_PROVIDER` | `anthropic` | `openrouter` (default) |
| API key | `ANTHROPIC_API_KEY` | `OPENROUTER_API_KEY` |
| `F1BOT_MODEL` | `claude-sonnet-5-5` unless set | `google/gemma-4-31b-it:free` unless set |

If the main model is busy, OpenRouter tries the fallbacks in `F1BOT_FALLBACK_MODELS` (by default Gemma 4 26B, then Nemotron 3 Ultra) within the same request, so it still counts once against the daily limit. Set `F1BOT_FALLBACK_MODELS = ""` during evals so every answer comes from the same model.

Avoid `openrouter/free`: it picks a different free model for each question, sometimes one too small to answer (a 1.7B model returned nothing on the first test). Keep one pinned model while running evals. Every trace records both the model asked for and the model that actually answered.

### Run it on the web (Streamlit Community Cloud)

1. Sign in at share.streamlit.io with GitHub and click **Create app**.
2. Pick the `bhavagn/f1bot` repo, branch `main`, main file `app.py`.
3. Under **Advanced settings**, paste the secrets:
   ```
   ANTHROPIC_API_KEY = "..."
   SUPABASE_URL = "..."
   SUPABASE_SERVICE_KEY = "..."
   ```
4. Deploy. Because the repo is private, the app is private to you until you invite viewers under **Share**.

Run `sql/002_traces.sql` in Supabase first, so traces survive restarts. Without the Supabase keys the app still works, but traces are lost whenever it restarts. Use **Download traces** in the sidebar to get them as JSON Lines.

## Loading sources into Supabase

`ingest.py` turns two kinds of source into chunks, embeds them with Voyage (`voyage-4-large`, 1024 dimensions) and saves them to the `chunks` table:

| Source | Command | Chunked by |
| --- | --- | --- |
| Knowledge base | `python ingest.py kb knowledge/f1` | One chunk per `##` section. Tables over 20 rows split into groups of 8, header repeated |
| FIA Sporting Regulations | `python ingest.py fia data/2026/<file>.pdf --season 2026` | One chunk per section (e.g. B3.1), long ones split at sub-sections |

Every chunk records `source_type`, `doc_type`, `season` and `chunk_version`, so the bot can filter by season and eval runs can tell which chunks they used.

### Setup

1. `python3 -m venv .venv && source .venv/bin/activate`
2. `pip install -r requirements.txt`
3. Run `sql/001_chunks.sql` in the Supabase SQL editor.
4. Copy `.env.example` to `.env` and add your Voyage and Supabase keys.
5. Put the latest Section B [Sporting] PDF from the FIA site in `data/2026/`.

### Always dry-run first

Add `--dry-run` to chunk without embedding or saving. It writes `chunks_preview_*.jsonl`. Read 10 to 15 chunks before the real run. Change a `CHUNK_VERSION` in `ingest.py` whenever you change how chunking works.
