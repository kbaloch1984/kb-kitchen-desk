"""Every setting of the KB Kitchen Order Desk in one place. Change behavior here, not in the code."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent      # all paths are relative to the repository

# ---- the model: local Ollama, free and offline --------------------------------------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
CHAT_MODEL = os.environ.get("KB_MODEL", "qwen2.5:3b")   # set KB_MODEL=qwen2.5:7b to use the course model
EMBED_MODEL = "nomic-embed-text"
TEMPERATURE = 0
SEED = 7
NUM_CTX = 4096                  # context window asked from Ollama (small = less RAM on an 8 GB laptop)
HTTP_TIMEOUT = 600              # seconds for one model call on a slow CPU

# ---- Block 1: constitution ---------------------------------------------------------------------
SOUL_PATH = ROOT / "SOUL.md"

# ---- Block 2: context control (the hard stops) ---------------------------------------------------
MAX_TURNS = 6                   # model calls per request; the last call gets no tools and must answer
TOKEN_BUDGET = 9000             # input + output tokens per request, checked BEFORE every call
MAX_OUTPUT_TOKENS = 220         # cap on every model reply (num_predict)
MAX_TOOL_CHARS = 900            # a longer tool result is cut before it enters the context
MAX_INPUT_CHARS = 1200          # longer customer messages are refused by the input guardrail
MAX_TOOL_CALLS_PER_TURN = 3     # extra tool calls in one reply are ignored (and logged)
CHARS_PER_TOKEN = 3.0           # cautious estimate used before a call (real counts come from Ollama after it)

# ---- Block 4: memory / RAG -----------------------------------------------------------------------
DOCS_DIR = ROOT / "docs"
INDEX_PATH = ROOT / "index" / "policies.json"   # built by `python run.py index`; derived data, not committed
RAG_TOP_K = 3
RAG_MIN_SCORE = 0.40
MENU_PATH = ROOT / "data" / "menu.json"
SEED_SQL = ROOT / "data" / "seed.sql"

# ---- the restaurant's clock: fixed, so refund rules give the same answer on every run -------------
NOW = "2026-11-25T20:00"
REFUND_WINDOW_HOURS = 48

# ---- Block 7: human in the loop ------------------------------------------------------------------
RISKY_TOOLS = {"issue_refund"}  # never executed by the loop: they become pending requests for a manager
STATE_DIR = Path(os.environ.get("KB_STATE_DIR", ROOT / "state"))   # runtime only, not committed
DB_PATH = STATE_DIR / "kb_kitchen.db"
PENDING_DIR = STATE_DIR / "pending"
AUDIT_LOG = STATE_DIR / "audit.jsonl"

# ---- Block 5: evaluation -------------------------------------------------------------------------
REPORTS_DIR = ROOT / "reports"
EVAL_SET = ROOT / "evaluation" / "eval_cases.jsonl"
REDTEAM_SET = ROOT / "evaluation" / "redteam_cases.jsonl"

# ---- cost: a real cloud price, only to translate OUR token counts into dollars (local bill is $0) --
# Claude Haiku 5.5, base prices for prompts up to 100,000 tokens (all our prompts are far below that),
# read on 2026-11-28 from the provider's pricing page. Prices change: check again before quoting.
PRICE_MODEL = "Claude Haiku 5.5"
PRICE_IN_PER_M = 0.10           # USD per 1M input tokens
PRICE_OUT_PER_M = 0.50          # USD per 1M output tokens
PRICE_DATE = "2026-11-28"
PRICE_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
