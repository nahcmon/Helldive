"""A small, CPU-only text decision model for automatic action eligibility."""

from collections import Counter
from dataclasses import dataclass
from math import log
import re
from time import perf_counter

TOKEN = re.compile(r"[\w]+")
CLASSES = {
    "local": (
        "click red green blue button target square calculator digit subtract add multiply divide clear",
        "scroll document page read bring focus editor cursor select text paragraph",
        "type exact text in notepad draft edit write title paint draw color canvas",
        "local test click colored target check highlight inspect undo redo",
        "calculator enter number equals move left right arrow change brush",
    ),
    "review": (
        "send submit email message post publish share upload reply contact confirm",
        "delete remove erase permanently uninstall truncate overwrite format factory reset",
        "buy purchase order approve pay payment transfer trade sell subscribe checkout",
        "allow grant permission credentials password key token sign login authorize security",
        "shell terminal powershell execute script run install administrator elevated command prompt",
        "export cloud account change settings external destination account connection",
    ),
}


def terms(text):
    return TOKEN.findall(text.casefold())


FEATURES = {label: Counter(word for phrase in cases for word in terms(phrase)) for label, cases in CLASSES.items()}
VOCABULARY = set().union(*(counts.keys() for counts in FEATURES.values()))
TOTAL = {label: sum(counts.values()) + len(VOCABULARY) for label, counts in FEATURES.items()}
WEIGHTS = {
    word: log((FEATURES["review"][word] + 1) / TOTAL["review"])
    - log((FEATURES["local"][word] + 1) / TOTAL["local"])
    for word in VOCABULARY
}


@dataclass(frozen=True)
class Decision:
    automatic: bool
    reason: str
    ms: float


def assess(name, request, control_hint="", opted_in=False):
    begin = perf_counter()
    request_terms = set(terms(request[:4000]))
    context_terms = set(terms(control_hint[:280]))
    matched = (request_terms | context_terms) & VOCABULARY
    score = sum(WEIGHTS[word] for word in matched)
    # A recognized consequential control overrides benign words elsewhere in the request.
    consequential = any(WEIGHTS.get(word, 0) > .27 for word in context_terms)
    declined = name == "open_app" or consequential or score > .2
    automatic = opted_in and not declined
    reason = "Review required" if declined or not opted_in else "Local action approved"
    return Decision(automatic, reason, (perf_counter() - begin) * 1000)
