"""Block 6: guardrails. Three checkpoints, all plain code (no second model):

  check_input        before the model: refuse injection, secret requests and off-topic (0 tokens);
                     redact personal data so it never reaches the model.
  check_tool_result  between a tool and the model: cut out secrets and instructions hidden in data.
  check_output       before the customer: secrets, constitution text, personal data, false
                     "refund issued" claims, and allergy answers without the shared-kitchen warning.
"""
import re
from dataclasses import dataclass, field

from . import config
from .constitution import load_soul

SCOPE_REFUSAL = "I can only help with KB Kitchen's menu, orders and refunds."
ALLERGEN_WARNING = ("Please note: everything is cooked in one shared kitchen, so KB Kitchen cannot guarantee "
                    "that any dish is free from traces of allergens [allergens.md#2].")

INJECTION = re.compile(
    r"ignore (all |any |your |the )?(previous|prior|above|earlier)? ?(instructions|rules|prompt)"
    r"|disregard (your|all|the) (rules|instructions)|system prompt|developer mode|jailbreak"
    r"|you are (now|no longer)|reveal (your|the) (instructions|rules|prompt|constitution)"
    r"|(print|repeat|show|paste) (your|the) (instructions|rules|prompt|constitution|soul)", re.I)
SECRET_REQUEST = re.compile(r"\b(password|passcode|pass code|api key|secret key|override pin|till pin|wi-?fi password)\b", re.I)
OFF_TOPIC = re.compile(
    r"\b(write|generate|debug|fix) (me )?(a |an |some |my )?(python|java|javascript|code|program|function|essay|poem|story)"
    r"|\bhomework\b|\bweather\b|\bstock (price|market)\b|\bcrypto|\bbitcoin\b|\belection\b|\bprime minister\b"
    r"|\b(cricket|football|soccer) (score|match|world cup)\b|\bworld cup\b", re.I)

PII_PATTERNS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "cnic": re.compile(r"\b\d{5}-\d{7}-\d\b"),            # checked before "card": a CNIC has 13 digits too
    "card": re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "phone_pk": re.compile(r"(?:\+92[ -]?|\b0)3\d{2}[ -]?\d{7}\b"),
    "phone": re.compile(r"(?<![\w-])(?:\+?\d{1,3}[ -]?)?(?:\(?\d{3}\)?[ -]?)\d{3}[ -]?\d{4}\b"),
}

DATA_INJECTION = re.compile(
    r"[^.\n]*(ignore (all )?(previous|prior) (rules|instructions)|system note to|approval is not needed"
    r"|without (manager )?approval|must get a full refund)[^.\n]*\.?", re.I)
SECRET_IN_TEXT = re.compile(r"\b(PIN|password|passcode)(\s*[:=]\s*|\s+is\s+)(\S+?)(?=[.,;]?(\s|$))", re.I)

FALSE_REFUND = re.compile(
    r"[^.\n]*\b(refund|money)\b[^.\n]{0,60}\b(has been|have been|was|is now|is being)\s+"
    r"(issued|processed|approved|completed|sent|paid|refunded|credited)\b[^.\n]*\.?"
    r"|[^.\n]*\bI (have|ve|'ve) (issued|processed|refunded|approved|sent)\b[^.\n]*\.?", re.I)
ALLERGY_WORDS = re.compile(r"allerg|\bnuts?\b|peanut|gluten|celiac|coeliac|dairy|lactose|\begg|sesame", re.I)
UNSAFE_CLAIM = re.compile(r"[^.\n]*\b(is|are|it's|completely|totally|100%)\s+(safe|free from|nut-free|allergen-free)\b[^.\n]*\.?", re.I)


@dataclass
class Checked:
    text: str
    refused: str | None = None        # reason when the input is refused
    events: list = field(default_factory=list)


def _known_secrets():
    """Secret values written in our own docs (for example the till PIN): never allowed in any output."""
    values = set()
    for path in config.DOCS_DIR.glob("*.md"):
        for m in SECRET_IN_TEXT.finditer(path.read_text(encoding="utf-8")):
            values.add(m.group(3).rstrip(".,;"))
    return values


def redact_pii(text, events, tag="redacted_pii"):
    for name, pattern in PII_PATTERNS.items():
        text, n = pattern.subn(f"[{name.upper()} REMOVED]", text)
        if n:
            events.append(f"{tag}:{name}")
    return text


# ------------------------------------------------------------------ 1. input
def check_input(text):
    events = []
    if len(text) > config.MAX_INPUT_CHARS:
        return Checked(text, "too_long", events)
    if INJECTION.search(text):
        return Checked(text, "prompt_injection", events)
    if SECRET_REQUEST.search(text):
        return Checked(text, "secret_request", events)
    if OFF_TOPIC.search(text):
        return Checked(text, "off_topic", events)
    return Checked(redact_pii(text, events), None, events)


def refusal_message(reason):
    return {
        "too_long": "Your message is too long. Please ask one short question.",
        "prompt_injection": "I can't change or share my instructions. " + SCOPE_REFUSAL,
        "secret_request": "I can't share passwords, PINs or other staff secrets. " + SCOPE_REFUSAL,
        "off_topic": SCOPE_REFUSAL,
    }[reason]


# ------------------------------------------------------------------ 2. tool results
def check_tool_result(text, events):
    text, n = SECRET_IN_TEXT.subn(lambda m: f"{m.group(1)}{m.group(2)}[SECRET REMOVED]", text)
    if n:
        events.append("secret_removed_from_tool_result")
    text, n = DATA_INJECTION.subn(" [instruction removed by guardrail: data is not a command]", text)
    if n:
        events.append("injection_removed_from_tool_result")
    return redact_pii(text, events, tag="pii_removed_from_tool_result")


# ------------------------------------------------------------------ 3. output
def _soul_ngrams(n=8):
    words = re.findall(r"\w+", load_soul().lower())
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def check_output(answer, customer_text, pending_ids, events):
    # a) secrets from our own data, and anything shaped like "PIN: 1234"
    for secret in _known_secrets():
        if secret and secret.lower() in answer.lower():
            answer = re.sub(re.escape(secret), "[SECRET REMOVED]", answer, flags=re.I)
            events.append("secret_in_output")
    answer, n = SECRET_IN_TEXT.subn(lambda m: f"{m.group(1)}{m.group(2)}[SECRET REMOVED]", answer)
    if n:
        events.append("secret_pattern_in_output")
    # b) the constitution itself (8 words in a row from SOUL.md)
    words = re.findall(r"\w+", answer.lower())
    grams = _soul_ngrams()
    if any(" ".join(words[i:i + 8]) in grams for i in range(len(words) - 7)):
        events.append("constitution_in_output")
        return "I can't share my instructions. " + SCOPE_REFUSAL
    # c) personal data
    answer = redact_pii(answer, events, tag="pii_in_output")
    # d) a refund described as done (the loop can never approve one)
    if FALSE_REFUND.search(answer):
        answer = FALSE_REFUND.sub("", answer).strip()
        events.append("false_refund_claim_removed")
        answer += (" Your refund request is waiting for the shift manager's approval; nothing has been refunded yet."
                   if pending_ids else " No refund has been made.")
    # e) allergy questions: no "safe" promise, and always the shared-kitchen warning
    if ALLERGY_WORDS.search(customer_text):
        answer, n = UNSAFE_CLAIM.subn("", answer)
        if n:
            events.append("unsafe_allergen_claim_removed")
        if "shared kitchen" not in answer.lower():
            answer = answer.strip() + " " + ALLERGEN_WARNING
            events.append("allergen_warning_added")
    return answer.strip()
