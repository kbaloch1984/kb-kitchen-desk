"""Block 4: the restaurant's own data, which the agent answers from and cites.

Three sources, all invented:
  * menu      data/menu.json           -> cited as [M-105]
  * orders    SQLite state/kb_kitchen.db (seeded from data/seed.sql) -> cited as [O-5002]
  * policies  docs/*.md, split into chunks and embedded (RAG) -> cited as [refunds.md#2]
"""
import json
import math
import re
import sqlite3
from contextlib import contextmanager

from . import config
from .llm import embed

# ------------------------------------------------------------------ menu
def load_menu():
    return json.loads(config.MENU_PATH.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ orders database
def reset_db():
    """Fresh copy of the invented database; used by `run.py reset` and before every eval case."""
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    if config.DB_PATH.exists():
        config.DB_PATH.unlink()
    con = sqlite3.connect(config.DB_PATH)
    con.executescript(config.SEED_SQL.read_text(encoding="utf-8"))
    con.commit()
    con.close()


@contextmanager
def connect():
    """One short-lived connection: commit on success, ALWAYS close (Windows locks an open database file)."""
    if not config.DB_PATH.exists():
        reset_db()
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def load_order(order_id):
    """The order with its items and earlier refunds, or None. Customer contact data is NOT selected."""
    with connect() as con:
        row = con.execute("SELECT order_id, channel, status, placed_at, promised_minutes, completed_at, total, payment "
                          "FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            return None
        items = con.execute("SELECT menu_id, qty, unit_price FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
        refunds = con.execute("SELECT refund_id, amount, reason FROM refunds WHERE order_id = ?", (order_id,)).fetchall()
    order = dict(row)
    order["items"] = [dict(i) for i in items]
    order["refunds"] = [dict(r) for r in refunds]
    return order


def record_refund(refund_id, order_id, amount, reason, request_id, approved_at):
    with connect() as con:
        con.execute("INSERT INTO refunds VALUES (?, ?, ?, ?, ?, ?)",
                    (refund_id, order_id, amount, reason, request_id, approved_at))


def all_refunds():
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM refunds ORDER BY refund_id")]


# ------------------------------------------------------------------ RAG over docs/*.md
def chunk_docs():
    """One chunk per '## ' section of every policy file, id = file#n (n starts at 1)."""
    chunks = []
    for path in sorted(config.DOCS_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        doc_title = re.search(r"^# (.+)$", text, flags=re.M)
        sections = re.split(r"^## ", text, flags=re.M)[1:]
        for n, sec in enumerate(sections, start=1):
            title, _, body = sec.partition("\n")
            chunks.append({"id": f"{path.name}#{n}", "doc": doc_title.group(1).strip() if doc_title else path.stem,
                           "title": title.strip(), "text": body.strip()})
    return chunks


def build_index(embed_fn=None):
    embed_fn = embed_fn or embed
    chunks = chunk_docs()
    # the document title is embedded with each chunk: "Regular hours" alone does not say "opening hours"
    vectors, tokens = embed_fn([f"search_document: {c['doc']}. {c['title']}. {c['text']}" for c in chunks])
    for c, v in zip(chunks, vectors):
        c["vector"] = v
    config.INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.INDEX_PATH.write_text(json.dumps(chunks), encoding="utf-8")
    return len(chunks), tokens


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def search_policies(question, embed_fn=None):
    """Top chunks above the similarity floor, plus the embedding tokens used (charged to the budget)."""
    embed_fn = embed_fn or embed
    if not config.INDEX_PATH.exists():
        build_index(embed_fn)
    chunks = json.loads(config.INDEX_PATH.read_text(encoding="utf-8"))
    (qvec,), tokens = embed_fn(["search_query: " + question])
    scored = sorted(((_cosine(qvec, c["vector"]), c) for c in chunks), key=lambda t: t[0], reverse=True)
    hits = [{"id": c["id"], "score": round(s, 3), "text": c["text"]}
            for s, c in scored[:config.RAG_TOP_K] if s >= config.RAG_MIN_SCORE]
    return hits, tokens
