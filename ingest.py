"""
Setup script for the F1 bot.

Turns source documents into chunks, embeds them with Voyage, and saves them
to the `chunks` table in Supabase. There are two kinds of source:

  kb   The beginner knowledge base in knowledge/f1/*.md
  fia  An FIA Sporting Regulations PDF

Always do a dry run first and read the preview file:
    python ingest.py kb knowledge/f1 --dry-run
    python ingest.py fia data/2026/sporting.pdf --season 2026 --dry-run

Then drop --dry-run to embed and save.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

# ---- Settings you'll change while experimenting ---------------------------
# Bump a CHUNK_VERSION every time you change how that source is chunked, so
# eval runs can tell which chunks they were tested against.
KB_CHUNK_VERSION = "kb-v1-h2"
FIA_CHUNK_VERSION = "fia-v1-section"
EMBED_MODEL = "voyage-4-large"
EMBED_DIM = 1024          # must match vector(1024) in sql/001_chunks.sql
MAX_WORDS = 800           # sections longer than this get split
BIG_TABLE_ROWS = 20       # tables longer than this are split into groups
ROWS_PER_CHUNK = 8        # rows per group when a big table is split
EMBED_BATCH = 64
INSERT_BATCH = 100


def count_words(text):
    return len(text.split())


def make_chunk(**fields):
    """Every chunk has the same fields, whatever its source."""
    chunk = {
        "source_type": None,    # "kb" or "fia_regs"
        "source_file": None,
        "doc_title": None,
        "doc_type": None,       # "evergreen", "season" or "regulation"
        "season": None,         # None for evergreen docs
        "issue": None,          # FIA rulebook issue number
        "section_id": None,     # e.g. "qualifying" or "B3.1"
        "part": 1,
        "title": None,          # section heading
        "parent": None,         # e.g. "B3: PROCEDURES DURING A COMPETITION"
        "content": None,        # what gets embedded and sent to Claude
        "chunk_version": None,
        "embed_model": EMBED_MODEL,
    }
    chunk.update(fields)
    chunk["word_count"] = count_words(chunk["content"])
    return chunk


# ============================================================================
# Knowledge base (Markdown)
# ============================================================================

NAV_LINE = re.compile(r"^\*\*Next:\*\*|^Back to \[")
LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
SKIP_SECTIONS = {"sources", "read next"}   # lists of links, not content
MIN_OVERVIEW_WORDS = 30                      # thinner intros are dropped


def read_front_matter(text):
    """Split '---' front matter from the body. Values are kept simple."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.index("\n---\n", 4)
    meta = {}
    for line in text[4:end].splitlines():
        key, _, value = line.partition(":")
        value = value.strip()
        if value in ("null", ""):
            value = None
        elif value.isdigit():
            value = int(value)
        meta[key.strip()] = value
    return meta, text[end + 5:]


def clean_lines(body):
    """Remove navigation and horizontal rules, and turn links into plain text.
    URLs add noise to embeddings and mean nothing to a reader of the chunk."""
    lines = []
    for line in body.splitlines():
        if NAV_LINE.match(line.strip()) or line.strip() == "---":
            continue
        lines.append(LINK.sub(r"\1", line))
    return lines


def split_sections(lines):
    """-> doc title, [(heading, [lines])]. Text before the first ## heading
    becomes an 'Overview' section."""
    title, sections = None, [("Overview", [])]
    for line in lines:
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            sections.append((line[3:].strip(), []))
        else:
            sections[-1][1].append(line)
    return title, [(h, ls) for h, ls in sections if "\n".join(ls).strip()]


def split_by_subheading(lines):
    """Split at ### headings, then merge neighbours while under MAX_WORDS.
    Tables are never cut because we only split at heading lines."""
    pieces, current = [], []
    for line in lines:
        if line.startswith("### ") and current:
            pieces.append(current)
            current = []
        current.append(line)
    pieces.append(current)

    merged, group = [], []
    for piece in pieces:
        if group and count_words("\n".join(group + piece)) > MAX_WORDS:
            merged.append(group)
            group = []
        group = group + piece
    merged.append(group)
    return merged


def split_big_table(lines):
    """If the section holds one table with more than BIG_TABLE_ROWS rows,
    return groups of ROWS_PER_CHUNK rows, each with the header repeated.
    Text before the table goes with the first group, text after with the last."""
    start = next((i for i, l in enumerate(lines) if l.startswith("|")), None)
    if start is None:
        return None
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    header, rows = lines[start:start + 2], lines[start + 2:end]
    if len(rows) <= BIG_TABLE_ROWS:
        return None

    before, after = lines[:start], lines[end:]
    batches = [rows[i:i + ROWS_PER_CHUNK] for i in range(0, len(rows), ROWS_PER_CHUNK)]
    if len(batches) > 1 and len(batches[-1]) < ROWS_PER_CHUNK // 2:
        batches[-2] += batches.pop()        # fold a small last group into the one before
    groups = [header + batch for batch in batches]
    groups[0] = before + groups[0]
    groups[-1] = groups[-1] + after
    return groups


def slug(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def kb_chunks(folder):
    chunks = []
    for path in sorted(Path(folder).glob("*.md")):
        meta, body = read_front_matter(path.read_text(encoding="utf-8"))
        doc_title, sections = split_sections(clean_lines(body))
        doc_title = meta.get("title") or doc_title

        for heading, lines in sections:
            if heading.lower() in SKIP_SECTIONS:
                continue
            if heading == "Overview" and count_words("\n".join(lines)) < MIN_OVERVIEW_WORDS:
                continue
            groups = split_big_table(lines)
            if groups is None:
                too_long = count_words("\n".join(lines)) > MAX_WORDS
                groups = split_by_subheading(lines) if too_long else [lines]

            for part, group in enumerate(groups, start=1):
                label = f"{doc_title} > {heading}"
                if len(groups) > 1:
                    label += f" (part {part} of {len(groups)})"
                chunks.append(make_chunk(
                    source_type="kb",
                    source_file=f"{path.parent.name}/{path.name}",
                    doc_title=doc_title,
                    doc_type=meta.get("doc_type"),
                    season=meta.get("season"),
                    section_id=slug(heading),
                    part=part,
                    title=heading,
                    parent=doc_title,
                    content=label + "\n\n" + "\n".join(group).strip(),
                    chunk_version=KB_CHUNK_VERSION,
                ))
    return chunks


# ============================================================================
# FIA Sporting Regulations (PDF)
# ============================================================================

# Lines that repeat on every page (header, footer, page number).
# If the dry run shows junk lines inside chunks, add a pattern here.
NOISE = [re.compile(p) for p in [
    r"^SECTION B\b",                       # SECTION B: SPORTING REGULATIONS
    r"^B\d+\s+20\d\d Formula 1",           # B5 2026 Formula 1: Sporting Regulations
    r"^©\s*20\d\d\b",                      # ©2026 Fédération Internationale ...
    r"^\d{1,2} [A-Z][a-z]+ 20\d\d$",       # 25 June 2026
    r"^Issue \d+$",                        # Issue 07
    r"^0?\s*B$",                           # stray "0  B" / "B" from the page band
]]
ARTICLE_RE = re.compile(r"^ARTICLE (B\d+)\s*:\s*(.+)$")        # ARTICLE B3: PROCEDURES ...
SECTION_RE = re.compile(r"^(B\d+\.\d+)(?!\.\d)\s+(\S.*)$")      # B3.1 Scrutineering
SUBSECTION_RE = re.compile(r"^B\d+\.\d+\.\d+\b")                # B3.1.2 Each car must ...
ENDS_WITH_PAGE_NO = re.compile(r"\s\d{1,3}$")                   # contents lines: "... 26"


def pdf_lines(pdf_path):
    import pymupdf

    lines = []
    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            for raw in page.get_text().splitlines():
                line = raw.strip()
                if line and not any(p.match(line) for p in NOISE):
                    lines.append(line)

    # Skip the cover and contents: the rules start at the first ARTICLE
    # heading that doesn't end in a page number.
    for i, line in enumerate(lines):
        if ARTICLE_RE.match(line) and not ENDS_WITH_PAGE_NO.search(line):
            return lines[i:]
    sys.exit("Couldn't find where the rules start. Compare ARTICLE_RE with the PDF text.")


def split_long_section(body_lines):
    """Split at sub-sections (B3.1.1 ...), then merge while under MAX_WORDS."""
    pieces, current = [], []
    for line in body_lines:
        if SUBSECTION_RE.match(line) and current:
            pieces.append(current)
            current = []
        current.append(line)
    pieces.append(current)

    merged, group = [], []
    for piece in pieces:
        if group and count_words("\n".join(group + piece)) > MAX_WORDS:
            merged.append(group)
            group = []
        group = group + piece
    merged.append(group)
    return merged


def fia_chunks(pdf_path, season, issue):
    chunks, article, section = [], None, None

    def close_section():
        if not section or not section["lines"]:
            return
        lines = section["lines"]
        groups = split_long_section(lines) if count_words("\n".join(lines)) > MAX_WORDS else [lines]
        for part, body in enumerate(groups, start=1):
            header = section["parent"]
            if "." in section["id"]:      # a section, not the article intro
                header += f"\n{section['id']} {section['title']}"
            if len(groups) > 1:
                header += f" (part {part} of {len(groups)})"
            chunks.append(make_chunk(
                source_type="fia_regs",
                source_file=Path(pdf_path).name,
                doc_title="FIA Formula 1 Sporting Regulations",
                doc_type="regulation",
                season=season,
                issue=issue,
                section_id=section["id"],
                part=part,
                title=section["title"],
                parent=section["parent"],
                content=header + "\n\n" + "\n".join(body),
                chunk_version=FIA_CHUNK_VERSION,
            ))

    for line in pdf_lines(pdf_path):
        m = ARTICLE_RE.match(line)
        if m:
            close_section()
            article = f"{m.group(1)}: {m.group(2).strip()}"
            # Text under an ARTICLE heading, before its first section.
            section = {"id": m.group(1), "title": m.group(2).strip(), "parent": article, "lines": []}
            continue
        m = SECTION_RE.match(line)
        if m and article:
            close_section()
            section = {"id": m.group(1), "title": m.group(2).strip(), "parent": article, "lines": []}
            continue
        if section:
            section["lines"].append(line)
    close_section()
    return chunks


def guess_issue(filename):
    m = re.search(r"iss(?:ue)?[_\s-]*0*(\d+)", filename, re.IGNORECASE)
    return m.group(1) if m else None


# ============================================================================
# Preview, embed, save
# ============================================================================

def preview(chunks, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    words = sorted(c["word_count"] for c in chunks)
    tiny = [f"{c['source_file']}#{c['section_id']}" for c in chunks if c["word_count"] < 25]
    print(f"\n{len(chunks)} chunks  |  words: min {words[0]}, "
          f"median {words[len(words) // 2]}, max {words[-1]}")
    print(f"Preview written to {out_path}. Read at least 10 chunks before going on.")
    if tiny:
        print(f"Very short chunks (check these are real): {', '.join(tiny[:15])}")
    print("\n--- First chunk ---\n" + chunks[0]["content"][:600])


def embed(chunks):
    import voyageai

    client = voyageai.Client()  # reads VOYAGE_API_KEY
    for i in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[i:i + EMBED_BATCH]
        result = client.embed(
            [c["content"] for c in batch],
            model=EMBED_MODEL,
            input_type="document",     # questions will use input_type="query"
            output_dimension=EMBED_DIM,
        )
        for chunk, vector in zip(batch, result.embeddings):
            chunk["embedding"] = vector
        print(f"Embedded {min(i + EMBED_BATCH, len(chunks))}/{len(chunks)}")


def save(chunks):
    from supabase import create_client

    db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    # Re-running replaces earlier chunks of the same files and chunk version,
    # so you never end up with duplicates.
    for source_file in sorted({c["source_file"] for c in chunks}):
        version = chunks[0]["chunk_version"]
        (db.table("chunks").delete()
           .eq("source_file", source_file)
           .eq("chunk_version", version)
           .execute())

    for i in range(0, len(chunks), INSERT_BATCH):
        db.table("chunks").insert(chunks[i:i + INSERT_BATCH]).execute()
    print(f"Saved {len(chunks)} chunks to Supabase.")


def main():
    parser = argparse.ArgumentParser(description="Load F1 sources into Supabase.")
    sub = parser.add_subparsers(dest="source", required=True)

    kb = sub.add_parser("kb", help="Markdown knowledge base folder")
    kb.add_argument("folder", type=Path)

    fia = sub.add_parser("fia", help="FIA Sporting Regulations PDF")
    fia.add_argument("pdf", type=Path)
    fia.add_argument("--season", type=int, required=True)
    fia.add_argument("--issue", help="Rulebook issue (read from the filename if left out)")

    for p in (kb, fia):
        p.add_argument("--dry-run", action="store_true", help="Chunk only. No embedding, no saving.")
    args = parser.parse_args()

    if args.source == "kb":
        if not args.folder.is_dir():
            sys.exit(f"Can't find folder {args.folder}")
        chunks = kb_chunks(args.folder)
        preview_path = Path("chunks_preview_kb.jsonl")
    else:
        if not args.pdf.exists():
            sys.exit(f"Can't find {args.pdf}")
        chunks = fia_chunks(args.pdf, args.season, args.issue or guess_issue(args.pdf.name))
        preview_path = Path(f"chunks_preview_fia_{args.season}.jsonl")

    if not chunks:
        sys.exit("No chunks found. Check the source format against the patterns in this script.")

    preview(chunks, preview_path)
    if args.dry_run:
        return

    from dotenv import load_dotenv
    load_dotenv()
    embed(chunks)
    save(chunks)


if __name__ == "__main__":
    main()
