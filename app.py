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
from dotenv import load_dotenv

load_dotenv()

KB_DIR = Path("knowledge/f1")
TRACE_FILE = Path("traces/traces.jsonl")
# Which AI answers. "openrouter" (default) uses free open-weight models through
# OpenRouter (https://openrouter.ai). "anthropic" uses Claude, which is paid.
PROVIDER = os.getenv("F1BOT_PROVIDER", "openrouter").strip().lower()
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openrouter": "google/gemma-4-31b-it:free"}
API_KEY_NAMES = {"anthropic": "ANTHROPIC_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
MODEL = os.getenv("F1BOT_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")
# OpenRouter only: models to try, in order, when the main one is busy. It's
# still one request against the daily limit. Set F1BOT_FALLBACK_MODELS to ""
# to turn fallbacks off, e.g. during evals where every answer must come from
# the same model. Each trace records the model that actually answered.
FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "F1BOT_FALLBACK_MODELS",
    "google/gemma-4-26b-a4b-it:free,nvidia/nemotron-3-ultra-550b-a55b:free",
).split(",") if m.strip() and m.strip() != MODEL]
# Open models often "think" before answering and those tokens count too,
# so they get a bigger budget.
MAX_TOKENS = 1024 if PROVIDER == "anthropic" else 4096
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


@st.cache_resource
def get_client():
    if PROVIDER == "anthropic":
        from anthropic import Anthropic
        return Anthropic()
    from openai import OpenAI
    return OpenAI(base_url="https://openrouter.ai/api/v1",
                  api_key=os.environ["OPENROUTER_API_KEY"])


def ask(kb, history):
    """Send the chat so far to the model. Returns the answer, the model that
    actually answered, token counts and the time taken."""
    client = get_client()
    chat = [{"role": m["role"], "content": m["content"]} for m in history]
    start = time.time()

    if PROVIDER == "anthropic":
        # The knowledge base is cached, so follow-ups don't pay for it again.
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=[
                {"type": "text", "text": SYSTEM_PROMPT},
                {"type": "text", "text": f"<knowledge_base>\n{kb}\n</knowledge_base>",
                 "cache_control": {"type": "ephemeral"}},
            ],
            messages=chat,
        )
        answer = "".join(b.text for b in response.content if b.type == "text")
        u = response.usage
        cached = getattr(u, "cache_read_input_tokens", 0) or 0
        tokens = {"input": u.input_tokens + cached, "cached": cached, "output": u.output_tokens}
        model_used = response.model
    else:
        system = f"{SYSTEM_PROMPT}\n\n<knowledge_base>\n{kb}\n</knowledge_base>"
        response = client.chat.completions.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "system", "content": system}] + chat,
            extra_body={"models": [MODEL] + FALLBACK_MODELS} if FALLBACK_MODELS else None,
        )
        choice = response.choices[0]
        answer = (choice.message.content or "").strip()
        if not answer:
            # Say why the reply is empty instead of showing a blank message.
            ran_out = choice.finish_reason == "length"
            answer = ("*[No answer. The model used its whole token budget "
                      f"({MAX_TOKENS}) without writing a reply.]*" if ran_out else
                      f"*[No answer. The model returned an empty reply "
                      f"(finish reason: {choice.finish_reason}).]*")
        u = response.usage
        details = getattr(u, "prompt_tokens_details", None)
        cached = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        tokens = {"input": u.prompt_tokens, "cached": cached, "output": u.completion_tokens}
        # openrouter/free picks a different free model each time: record which one.
        model_used = response.model

    return answer, model_used, tokens, int((time.time() - start) * 1000)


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

if PROVIDER not in API_KEY_NAMES:
    st.error(f"F1BOT_PROVIDER must be one of: {', '.join(API_KEY_NAMES)}. It's set to '{PROVIDER}'.")
    st.stop()
if not os.getenv(API_KEY_NAMES[PROVIDER]):
    st.error(f"Add {API_KEY_NAMES[PROVIDER]} to your secrets (or .env file), then restart.")
    st.stop()

kb, kb_version = load_kb()

with st.sidebar:
    st.subheader("Test settings")
    st.write("**Mode:** whole knowledge base in prompt")
    st.write(f"**Provider:** {PROVIDER}")
    st.write(f"**Model:** {MODEL}")
    if PROVIDER == "openrouter":
        st.caption("Fallbacks if busy: " + (", ".join(FALLBACK_MODELS) or "off"))
    if MODEL == "openrouter/free":
        st.caption("openrouter/free picks a different free model per question. "
                   "Pin one model with F1BOT_MODEL before running evals.")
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
                answer, model_used, tokens, latency_ms = ask(kb, st.session_state.messages)
            except Exception as e:  # show API problems in the page, not a stack trace
                st.session_state.messages.pop()
                text = str(e)
                if "429" in text and "per-day" in text.lower():
                    st.error("You've used today's free requests on OpenRouter (50 a day). "
                             f"They reset at 05:30 IST. Details: {e}")
                elif "429" in text:
                    st.error("The free model is busy right now: its provider is turning "
                             "away requests. Wait a minute and ask again. "
                             f"Details: {e}")
                else:
                    st.error(f"The request failed: {e}")
                st.stop()

        trace_id = uuid.uuid4().hex[:12]
        meta = (f"{model_used} · {latency_ms / 1000:.1f}s · {tokens['input']} tokens in "
                f"({tokens['cached']} cached) · {tokens['output']} out")
        log({
            "type": "answer",
            "trace_id": trace_id,
            "at": datetime.now(timezone.utc).isoformat(),
            "mode": "full_kb",
            "provider": PROVIDER,
            "model": MODEL,
            "model_used": model_used,
            "prompt_version": PROMPT_VERSION,
            "kb_version": kb_version,
            "question": question,
            "turn": len(st.session_state.messages) // 2 + 1,
            "answer": answer,
            "input_tokens": tokens["input"],
            "cached_tokens": tokens["cached"],
            "output_tokens": tokens["output"],
            "latency_ms": latency_ms,
        })
        st.session_state.messages.append(
            {"role": "assistant", "content": answer, "meta": meta, "trace_id": trace_id})
        st.rerun()
