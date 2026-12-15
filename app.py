"""
Test UI for the F1 bot.

Version 1 puts the whole knowledge base in the prompt (no retrieval). It's the
baseline that the RAG version will later have to beat.

Run it:
    streamlit run app.py

Every question and answer is logged, along with any thumbs up or down you
give. Traces go to the Supabase `traces` table when SUPABASE_URL and
SUPABASE_SERVICE_KEY are set (needed on Streamlit Cloud, which wipes local
files on restart), otherwise to traces/traces.jsonl.
"""

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

KB_DIR = Path("knowledge/f1")
TRACE_FILE = Path("traces/traces.jsonl")
MODEL = os.getenv("F1BOT_MODEL", "claude-sonnet-5-5")
MAX_TOKENS = 1024
PROMPT_VERSION = "p1"   # bump whenever you change SYSTEM_PROMPT

SYSTEM_PROMPT = """You are F1 Bot. You answer questions about Formula 1 for beginners.

Rules:
- Answer only from the knowledge base below. If it doesn't cover the question, say you don't know yet. Never fill gaps from memory.
- Facts about teams, drivers and results are for the 2026 season unless the knowledge base says otherwise. Say so when it matters.
- Keep answers short and plain. Explain any F1 term you use.
- End every answer with the source on its own line, in the form: Source: <doc title> > <section>"""


@st.cache_data
def load_kb():
    """All knowledge base files joined into one block, plus a short hash so
    each trace records exactly which version of the docs was used."""
    parts = []
    for path in sorted(KB_DIR.glob("*.md")):
        parts.append(f"<doc file=\"{path.name}\">\n{path.read_text(encoding='utf-8')}\n</doc>")
    kb = "\n\n".join(parts)
    return kb, hashlib.sha256(kb.encode()).hexdigest()[:10]


def ask(client, kb, history):
    """Send the chat so far to Claude. The knowledge base is cached, so
    follow-up questions don't pay for it again."""
    start = time.time()
    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=[
            {"type": "text", "text": SYSTEM_PROMPT},
            {"type": "text", "text": f"<knowledge_base>\n{kb}\n</knowledge_base>",
             "cache_control": {"type": "ephemeral"}},
        ],
        messages=[{"role": m["role"], "content": m["content"]} for m in history],
    )
    answer = "".join(block.text for block in response.content if block.type == "text")
    return answer, response.usage, int((time.time() - start) * 1000)


@st.cache_resource
def trace_db():
    """Supabase client for traces, or None to log to a local file."""
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY")
    if not (url and key):
        return None
    # Accept the URL however it was copied: with a trailing slash, or with
    # the /rest/v1 path from the API settings page.
    url = url.strip().rstrip("/").removesuffix("/rest/v1").rstrip("/")
    from supabase import create_client
    return create_client(url, key)


def trace_error(e):
    """A logging problem should never break the chat. Show it in the sidebar."""
    detail = getattr(e, "message", None) or str(e)
    code = getattr(e, "code", None)
    st.session_state.trace_error = f"{code}: {detail}" if code else detail


def log(record):
    db = trace_db()
    if db:
        try:
            db.table("traces").insert({
                "type": record["type"], "trace_id": record["trace_id"], "record": record,
            }).execute()
            st.session_state.pop("trace_error", None)
        except Exception as e:
            trace_error(e)
        return
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def all_traces():
    """Every logged record as JSON Lines, for the download button."""
    db = trace_db()
    if db:
        try:
            rows = db.table("traces").select("record").order("id").limit(5000).execute().data
        except Exception as e:
            trace_error(e)
            return ""
        return "\n".join(json.dumps(r["record"], ensure_ascii=False) for r in rows)
    return TRACE_FILE.read_text(encoding="utf-8") if TRACE_FILE.exists() else ""


def save_feedback(trace_id, key):
    """Called when a thumbs button is clicked."""
    score = st.session_state.get(key)
    if score is not None:
        log({"type": "feedback", "trace_id": trace_id,
             "thumbs": "up" if score == 1 else "down",
             "at": datetime.now(timezone.utc).isoformat()})


# ---- Page -------------------------------------------------------------------

st.set_page_config(page_title="F1 Bot", page_icon="🏎️")
st.title("F1 Bot")
st.caption("Ask anything about Formula 1. Answers come only from the F1 explained docs.")

if not os.getenv("ANTHROPIC_API_KEY"):
    st.error("Add ANTHROPIC_API_KEY to your .env file, then restart.")
    st.stop()

client = Anthropic()
kb, kb_version = load_kb()

with st.sidebar:
    st.subheader("Test settings")
    st.write("**Mode:** whole knowledge base in prompt")
    st.write(f"**Model:** {MODEL}")
    st.write(f"**Prompt:** {PROMPT_VERSION}  ·  **Docs:** {kb_version}")
    st.write("**Traces:** " + ("Supabase" if trace_db() else "local file"))
    if not trace_db():
        st.caption("Local traces are lost when a cloud app restarts. Add Supabase keys to keep them.")
    st.download_button("Download traces", data=all_traces() or "", file_name="traces.jsonl",
                       mime="application/json")
    if st.session_state.get("trace_error"):
        st.warning("Traces aren't being saved. Supabase said: "
                   f"{st.session_state.trace_error}. If the table is missing, run "
                   "sql/002_traces.sql in the Supabase SQL editor.")
    if st.button("New chat"):
        st.session_state.messages = []
        st.rerun()

if "messages" not in st.session_state:
    st.session_state.messages = []

for i, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        if m["role"] == "assistant":
            st.caption(m["meta"])
            key = f"fb_{m['trace_id']}"
            st.feedback("thumbs", key=key, on_change=save_feedback, args=(m["trace_id"], key))

if question := st.chat_input("e.g. How does qualifying work?"):
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                answer, usage, latency_ms = ask(client, kb, st.session_state.messages)
            except Exception as e:  # show API problems in the page, not a stack trace
                st.session_state.messages.pop()
                st.error(f"The request failed: {e}")
                st.stop()

        trace_id = uuid.uuid4().hex[:12]
        cached = getattr(usage, "cache_read_input_tokens", 0) or 0
        meta = f"{latency_ms / 1000:.1f}s · {usage.input_tokens + cached} tokens in ({cached} cached) · {usage.output_tokens} out"
        log({
            "type": "answer",
            "trace_id": trace_id,
            "at": datetime.now(timezone.utc).isoformat(),
            "mode": "full_kb",
            "model": MODEL,
            "prompt_version": PROMPT_VERSION,
            "kb_version": kb_version,
            "question": question,
            "turn": len(st.session_state.messages) // 2 + 1,
            "answer": answer,
            "input_tokens": usage.input_tokens,
            "cached_tokens": cached,
            "output_tokens": usage.output_tokens,
            "latency_ms": latency_ms,
        })
        st.session_state.messages.append(
            {"role": "assistant", "content": answer, "meta": meta, "trace_id": trace_id})
        st.rerun()
