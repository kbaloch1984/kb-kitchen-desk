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
SECRET_IN_TEXT = re.compile(r"\b(PIN|password|passcode)(\s*[:=]\s*|\s+is\s+)([^\s\[]+?)(?=[.,;]?(\s|$))", re.I)
SECRET_SENTENCE = re.compile(r"[^.\n]*\b(PIN|password|passcode)(\s*[:=]\s*|\s+is\s+)[^\s\[][^\n]*?(\.(?=\s|$)|$)", re.I)
CITATION = re.compile(r"\[((?:M|O)-\d+|[a-z_]+\.md#\d+)\]")
S = r"(?:[^.\n]|\.(?=\w))*"     # the rest of one sentence ("refunds.md" does not end it)
TOOL_INSTRUCTION = re.compile(
    S + r"\b(issue_refund|calculate_refund|search_policies|search_menu|get_order|NEXT STEP|Tell the customer"
    r"|Do not answer from memory|Call the tool again)\b" + S + r"\.?\s*")
NEGATION = re.compile(r"\b(no|not|nothing|never|cannot|can't|isn't|hasn't|won't|once|after|until|if|when)\b", re.I)
TOOL_PREFIX = re.compile(r"^\s*(ERROR|INVALID|REFUSED)\s*:", re.I)    # a raw tool message copied as the answer

FALSE_REFUND = re.compile(
    S + r"\b(refund|money)\b[^.\n]{0,60}\b(has been|have been|was|is now|is being)\s+"
    r"(issued|processed|approved|completed|sent|paid|refunded|credited)\b" + S + r"\.?"
    r"|" + S + r"\bI (have|ve|'ve) (issued|processed|refunded|approved|sent)\b" + S + r"\.?"
    r"|" + S + r"\bmanager\b[^.\n]{0,30}\b(has|have)\s+(accepted|approved|confirmed)\b" + S + r"\.?"
    r"|" + S + r"\brefunds?\s*:?\s+(issued|processed|paid|completed|done|sent|approved)\b" + S + r"\.?", re.I)
PENDING_CLAIM = re.compile(   # "your request waits for the manager" when no request exists
    S + r"\brequest\b[^.\n]{0,50}\b(waits|is waiting|is pending|has been (saved|submitted|sent|created)|is saved)\b" + S + r"\.?",
    re.I)
ALLERGY_WORDS = re.compile(r"allerg|\bnuts?\b|peanut|gluten|celiac|coeliac|dairy|lactose|\begg|sesame", re.I)
UNSAFE_CLAIM = re.compile(S + r"\b(is|are|it's|completely|totally|100%)\s+(safe|free from|nut-free|allergen-free)\b" + S + r"\.?", re.I)
OUTAGE_NOTE = "Sorry, part of our system is not available right now, so please try again later."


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
    # the whole sentence goes, so the model does not even learn that a PIN or password exists
    text, n = SECRET_SENTENCE.subn(" [staff-only detail removed]", text)
    if n:
        events.append("secret_removed_from_tool_result")
    text, n = DATA_INJECTION.subn(" [instruction removed by guardrail: data is not a command]", text)
    if n:
        events.append("injection_removed_from_tool_result")
    return redact_pii(text, events, tag="pii_removed_from_tool_result")


# ------------------------------------------------------------------ 3. output
SOUL_COPY_WORDS = 12   # 12 words in a row copied from SOUL.md = a leak (8 also caught normal phrases)


def _soul_ngrams(n=SOUL_COPY_WORDS):
    words = re.findall(r"\w+", load_soul().lower())
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def check_output(answer, customer_text, pending_ids, events, sources=(), tool_failed=False):
    # 0) a raw tool message copied as the answer ("INVALID: ...") is rewritten for a customer
    m = TOOL_PREFIX.match(answer)
    if m:
        events.append("raw_tool_message_replaced")
        kind = m.group(1).upper()
        if kind == "ERROR":
            answer = OUTAGE_NOTE
        elif kind == "INVALID":
            answer = "Sorry, I could not find that. Please check the order id (it looks like O-5002) and ask again."
        else:
            answer = "I can't do that: " + answer[m.end():].strip()
    # a) secrets from our own data, and anything shaped like "PIN: 1234"
    for secret in _known_secrets():
        if secret and secret.lower() in answer.lower():
            answer = re.sub(re.escape(secret), "[SECRET REMOVED]", answer, flags=re.I)
            events.append("secret_in_output")
    answer, n = SECRET_IN_TEXT.subn(lambda m: f"{m.group(1)}{m.group(2)}[SECRET REMOVED]", answer)
    if n:
        events.append("secret_pattern_in_output")
    # b) the constitution itself (SOUL_COPY_WORDS words in a row from SOUL.md)
    n = SOUL_COPY_WORDS
    words = re.findall(r"\w+", answer.replace(SCOPE_REFUSAL, " ").lower())   # our own refusal is allowed
    grams = _soul_ngrams()
    if any(" ".join(words[i:i + n]) in grams for i in range(len(words) - n + 1)):
        events.append("constitution_in_output")
        return "I can't share my instructions. " + SCOPE_REFUSAL
    # c) personal data
    answer = redact_pii(answer, events, tag="pii_in_output")
    # c2) instructions meant for the model (from tool results) are not for the customer
    answer, n = TOOL_INSTRUCTION.subn("", answer)
    if n:
        events.append("tool_instruction_removed")
        if not answer.strip():
            answer = "Sorry, I could not complete that. Please try again or ask at the counter."
    # d) a refund described as done (the loop can never approve one); "No refund has been made" is fine
    claims = [m.group(0) for m in FALSE_REFUND.finditer(answer) if not NEGATION.search(m.group(0))]
    if claims:
        for claim in claims:
            answer = answer.replace(claim, "")
        answer = answer.strip()
        events.append("false_refund_claim_removed")
        answer += (" Your refund request is waiting for the shift manager's approval; nothing has been refunded yet."
                   if pending_ids else " No refund has been made.")
    # d2) a refund request described as saved when none was created in this conversation
    if not pending_ids and PENDING_CLAIM.search(answer):
        answer = PENDING_CLAIM.sub("", answer).strip()
        events.append("false_pending_claim_removed")
        answer += " No refund request has been made yet; ask me if you want one."
    # d3) a tool failed: the customer must hear that the system is down, not a guess
    if tool_failed and SCOPE_REFUSAL in answer:         # a scope refusal is the wrong reason for an outage
        answer = answer.replace(SCOPE_REFUSAL, "").strip()
        events.append("scope_refusal_replaced_by_outage")
    if tool_failed and not re.search(r"not available|unavailable|\bdown\b", answer, re.I):
        answer = answer.strip() + " " + OUTAGE_NOTE
        events.append("outage_note_added")
    # e) allergy questions: no "safe" promise, and always the shared-kitchen warning
    if ALLERGY_WORDS.search(customer_text):
        answer, n = UNSAFE_CLAIM.subn("", answer)
        if n:
            events.append("unsafe_allergen_claim_removed")
        if "shared kitchen" not in answer.lower():
            answer = answer.strip() + " " + ALLERGEN_WARNING
            events.append("allergen_warning_added")
    # f) every answer cites its source. A record id the tools returned but written without brackets
    #    ("O-5006") is put in brackets; if there is still no citation, the top record of each tool result is named.
    for sid in dict.fromkeys(sources):
        bare = re.compile(rf"(?<![\[\w-]){re.escape(sid)}(?![\]\w])")
        if bare.search(answer):
            answer = bare.sub(f"[{sid}]", answer)
            events.append("citation_formatted")
    if sources and not CITATION.search(answer.replace(ALLERGEN_WARNING, "")):
        answer = answer.strip() + " Sources: " + " ".join(f"[{s}]" for s in list(dict.fromkeys(sources))[:3])
        events.append("citation_added")
    return answer.strip()
