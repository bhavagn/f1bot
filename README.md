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
