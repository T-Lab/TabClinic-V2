"""Offline, explainable typo evidence for table rule nodes.

Unknown words are not errors. Supported candidates, ambiguity and phrase
context are returned separately. Only 'likely_typo' is eligible for a tree
error branch. No data is edited; no files, network or model are accessed.
"""
from collections import Counter
from functools import lru_cache
import json
import re

VERSION = "sample-typo-v1"


def word_tokens(value):
    return [(m.group().casefold(), m.start(), m.end()) for m in re.finditer(r"[^\W\d_]+", str(value), re.UNICODE)]


def build_typo_profile(rows, columns, *, min_support=3, closed_domains=None):
    if not rows or min_support < 2:
        raise ValueError("Nonempty sample and repeated-word support required")
    fields = {}
    for col in columns:
        if col not in columns:
            continue
        counts, phrases = Counter(), set()
        for row in rows:
            # One row is one donor, rather than repeated tokens in one phrase.
            phrase = tuple(t[0] for t in word_tokens(row.get(col, "")))
            counts.update(set(phrase))
            phrases.add(phrase)
        trusted = {w: n for w, n in sorted(counts.items()) if n >= min_support and len(w) >= 3}
        fields[col] = {"words": trusted, "phrases": [list(p) for p in sorted(phrases)]}
    domains = {c: sorted({str(v).strip().casefold() for v in values}) for c, values in (closed_domains or {}).items() if c in columns}
    return {"version": VERSION, "source_rows": len(rows), "min_support": min_support,
            "fields": fields, "closed_domains": domains,
            "policy": "Unknown words abstain; unique supported x-mask or one-edit with >=2 phrase anchors can flag; ambiguous candidates need review; declared domains are explicit schema policy"}


def one_edit_kind(token, candidate):
    """One substitution, insertion, deletion, or adjacent transposition."""
    if token == candidate or abs(len(token) - len(candidate)) > 1:
        return None
    if len(token) == len(candidate):
        positions = [i for i, (a, b) in enumerate(zip(token, candidate)) if a != b]
        if len(positions) == 1:
            return "substitution"
        if len(positions) == 2:
            i, j = positions
            if j == i + 1 and token[i] == candidate[j] and token[j] == candidate[i]:
                return "transposition"
        return None
    longer, shorter = (token, candidate) if len(token) > len(candidate) else (candidate, token)
    i = next((i for i, (a, b) in enumerate(zip(longer, shorter)) if a != b), len(shorter))
    if longer[:i] + longer[i+1:] == shorter:
        return "extra_character" if len(token) > len(candidate) else "missing_character"
    return None


def _plural_pair(a, b):
    return a + "s" == b or b + "s" == a or a + "es" == b or b + "es" == a


def _context_anchors(query, candidate, phrases):
    others = set(query) - {candidate}
    return max((len(others & (set(phrase) - {candidate})) for phrase in phrases if candidate in phrase), default=0)


@lru_cache(maxsize=50000)
def _check_serialized(value, column, serialized):
    profile = json.loads(serialized)
    if profile.get("version") != VERSION:
        raise ValueError("Unsupported typo profile version")
    text = str(value)
    token = text.strip().casefold()
    if token in {"", "empty"}:
        return json.dumps({"status": "no_evidence", "matches": [], "reason": "missingness belongs to its own check"})
    domain = profile["closed_domains"].get(column)
    if domain is not None:
        if token in domain:
            return json.dumps({"status": "known", "matches": []})
        candidates = [{"candidate": c, "edit_kind": one_edit_kind(token, c)} for c in domain if one_edit_kind(token, c)]
        status = "likely_typo" if len(candidates) == 1 else "review" if candidates else "no_evidence"
        return json.dumps({"status": status, "matches": [{"token": token, "start": 0, "end": len(text),
                           "candidates": candidates, "basis": "explicit_closed_domain", "status": status}] if candidates else []})
    field = profile["fields"].get(column)
    if field is None:
        return json.dumps({"status": "no_evidence", "matches": [], "reason": "field outside typo scope"})
    words, phrases = field["words"], field["phrases"]
    query = [t[0] for t in word_tokens(text)]
    matches = []
    for word, start, end in word_tokens(text):
        if not word.isascii() or len(word) < 4 or len(word) > 40 or word in words:
            continue
        masked, edits = [], []
        for candidate, support in words.items():
            if not candidate.isascii() or len(candidate) < 4 or _plural_pair(word, candidate):
                continue
            is_mask = ("x" in word and len(candidate) == len(word) and
                       all(a == b or a == "x" for a, b in zip(word, candidate)) and word != candidate)
            kind = "x_substitution" if is_mask else one_edit_kind(word, candidate)
            if kind is None:
                continue
            anchors = _context_anchors([w for w in query if w != word], candidate, phrases)
            item = {"candidate": candidate, "support_rows": support, "edit_kind": kind,
                    "changed_characters": sum(a != b for a, b in zip(word, candidate)) if is_mask else 1,
                    "phrase_anchors": anchors}
            (masked if is_mask else edits).append(item)
        candidates = masked if masked else edits
        if not candidates:
            continue
        candidates.sort(key=lambda c: (-c["phrase_anchors"], -c["support_rows"], c["candidate"]))
        # Multiple equally plausible words are evidence to review, not to flag.
        unique = len(candidates) == 1
        # In names/addresses, e.g. southeast vs southwest can be legitimate
        # even with matching phrase context. Generic substitutions need review.
        generic_allowed = (candidates[0]["edit_kind"] != "substitution")
        strong = unique and (bool(masked) or generic_allowed and candidates[0]["phrase_anchors"] >= 2)
        matches.append({"token": word, "start": start, "end": end, "status": "likely_typo" if strong else "review",
                        "basis": "unique_supported_x_substitution" if strong and masked else
                                 "unique_one_edit_with_phrase_context" if strong else "ambiguous_or_insufficient_context",
                        "candidates": candidates})
    status = "likely_typo" if any(m["status"] == "likely_typo" for m in matches) else "review" if matches else "no_evidence"
    return json.dumps({"status": status, "matches": matches})


def typo_check(value, column, profile):
    """Return fresh evidence; no automatic cell correction or probability."""
    serialized = json.dumps(profile, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return json.loads(_check_serialized(str(value), str(column), serialized))
