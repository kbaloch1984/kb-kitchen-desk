"""Talking to the local model. Plain HTTP to Ollama's native API, no SDK, so every field is visible.

chat()  -> one model call with tools; returns a Reply with the text, the tool calls and the REAL token
           counts that Ollama reports (prompt_eval_count, eval_count).
embed() -> vectors for RAG (nomic-embed-text).
"""
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import config


@dataclass
class Reply:
    text: str
    tool_calls: list = field(default_factory=list)   # [{"name": str, "arguments": dict}]
    tokens_in: int = 0
    tokens_out: int = 0


class ModelError(RuntimeError):
    """Ollama is not running, the model is missing, or the call timed out."""


def _post(path, body):
    req = urllib.request.Request(config.OLLAMA_URL + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=config.HTTP_TIMEOUT) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise ModelError(f"Ollama answered {exc.code}: {exc.read().decode(errors='replace')[:200]}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise ModelError(f"cannot reach Ollama at {config.OLLAMA_URL}: {exc}") from exc


# A small model sometimes writes the tool call as JSON text instead of a real tool call.
# We accept exactly that shape (and nothing looser), so the call still goes through the same checks.
_JSON_CALL = re.compile(r"^\s*(?:```(?:json)?\s*)?(\{.*\})\s*(?:```)?\s*$", re.S)


def parse_text_tool_call(text, known_tools):
    m = _JSON_CALL.match(text or "")
    if not m:
        return []
    try:
        obj = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    if isinstance(obj, dict) and obj.get("name") in known_tools and isinstance(obj.get("arguments", {}), dict):
        return [{"name": obj["name"], "arguments": obj.get("arguments", {})}]
    return []


class OllamaLLM:
    def __init__(self, model=None):
        self.model = model or config.CHAT_MODEL

    def chat(self, messages, tools=None):
        body = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": config.TEMPERATURE, "seed": config.SEED,
                        "num_predict": config.MAX_OUTPUT_TOKENS, "num_ctx": config.NUM_CTX},
        }
        if tools:
            body["tools"] = tools
        data = _post("/api/chat", body)
        msg = data.get("message", {})
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function", {})
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            calls.append({"name": fn.get("name", ""), "arguments": args})
        text = msg.get("content") or ""
        if not calls and tools:
            calls = parse_text_tool_call(text, {t["function"]["name"] for t in tools})
            if calls:
                text = ""
        return Reply(text=text, tool_calls=calls,
                     tokens_in=data.get("prompt_eval_count", 0), tokens_out=data.get("eval_count", 0))


def embed(texts):
    """Embeddings for a list of texts, plus the number of tokens Ollama counted for them."""
    data = _post("/api/embed", {"model": config.EMBED_MODEL, "input": texts})
    return data["embeddings"], data.get("prompt_eval_count", 0)
