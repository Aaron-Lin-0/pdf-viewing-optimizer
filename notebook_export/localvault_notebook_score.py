"""Deterministic, reference-based checks for notebook transcription JSON. No model or TeX execution."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from .localvault_notebook_vision import latex


VERSION = 5
TOKEN = re.compile(r"\\[a-zA-Z]+|\\.|[0-9]+(?:\.[0-9]+)?|[^\s]")
SPACE = {r"\,", r"\;", r"\!", r"\:", "\\ ", r"\quad", r"\qquad", r"\displaystyle"}
GROUPS = {"(": ")", "[": "]", "{": "}"}
UNARY_ACCENTS = {
    r"\dot", r"\ddot", r"\dddot",
    r"\vec", r"\overrightarrow", r"\hat", r"\widehat",
    r"\bar", r"\overline", r"\tilde", r"\widetilde",
    r"\underline", r"\mathbf", r"\boldsymbol",
}
SIGN_TOKENS = {"+", "-", r"\pm", r"\mp"}
DOT_TOKENS = {r"\dot", r"\ddot", r"\dddot", "'", r"\prime"}
FRAME_CMDS = {r"\boxed", r"\fbox"}
LEFT_RIGHT_DELIMS = {
    "(", ")", "[", "]", "|", r"\|", r"\{", r"\}", r"\langle", r"\rangle", ".",
}
FIELDS = ("expected", "variants", "wrong", "wrong_end", "wrong_prefix", "watch")


def tokenize_strict(value):
    """Literal token sequence preserving spacing, braces, delimiters and Unicode minus."""
    return tuple(TOKEN.findall(value))


def normalize(value):
    """Compare complete token sequences. Never collapse control words into adjacent symbols.

    Unifies only benign presentation differences:
      - Unicode minus U+2212 -> '-'
      - Drops pure spacing commands and \\displaystyle
      - Drops \\left/\\right before standard delimiters including | and \\|
      - Unifies \\dfrac/\\tfrac -> \\frac
      - Drops braces around a single token after _, ^, or unary accent commands
    Does NOT drop signs, dots, accents, \\boxed, coordinate frame marks, or multi-token grouping.
    """
    # In math only, preserve both the attachment and the number of primes.
    # Literal token comparison still distinguishes the source spellings.
    tokens = TOKEN.findall(value.replace("−", "-").replace("′", "'").replace("″", "''"))
    result = []
    for i, token in enumerate(tokens):
        if token in SPACE:
            continue
        if (
            token in (r"\left", r"\right")
            and i + 1 < len(tokens)
            and tokens[i + 1] in LEFT_RIGHT_DELIMS
        ):
            continue
        if token in (r"\dfrac", r"\tfrac"):
            token = r"\frac"
        result.append(token)
    # Only singleton script or unary accent groups, never fraction operands or multi-token exponents.
    out = []
    i = 0
    while i < len(result):
        if (
            result[i] == "^"
            and i + 1 < len(result)
            and result[i + 1] == r"\prime"
            and out
            and out[-1] != "{"
        ):
            out.append("'")
            i += 2
            continue
        if (
            result[i] == "^"
            and i + 3 < len(result)
            and result[i + 1] == "{"
            and result[i + 2] == r"\prime"
            and result[i + 3] == "}"
            and out
            and out[-1] != "{"
        ):
            out.append("'")
            i += 4
            continue
        out.append(result[i])
        if (
            (result[i] in ("_", "^") or result[i] in UNARY_ACCENTS)
            and i + 3 < len(result)
            and result[i + 1] == "{"
            and result[i + 3] == "}"
            and re.fullmatch(r"[a-zA-Z0-9]|\\[a-zA-Z]+", result[i + 2])
        ):
            out.append(result[i + 2])
            i += 3
        i += 1
    return tuple(out)


def _strip_cmd_keep_arg(tokens, cmds):
    out = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in cmds:
            if i + 1 < len(tokens) and tokens[i + 1] == "{":
                depth = 0
                j = i + 1
                while j < len(tokens):
                    if tokens[j] == "{":
                        depth += 1
                    elif tokens[j] == "}":
                        depth -= 1
                        if depth == 0:
                            out.extend(_strip_cmd_keep_arg(tokens[i + 2 : j], cmds))
                            i = j + 1
                            break
                    j += 1
                else:
                    i += 1
                continue
            i += 1
            continue
        out.append(tok)
        i += 1
    return tuple(out)


def _classify_unlisted_mismatch(eq, references):
    """Detect high-confidence critical mutations (sign flip/drop, dot/accent/frame/grouping)."""
    eq_nosign = tuple(t for t in eq if t not in SIGN_TOKENS)
    eq_nodot = tuple(t for t in eq if t not in DOT_TOKENS)
    eq_unframed = _strip_cmd_keep_arg(eq, FRAME_CMDS)
    eq_noaccent = tuple(t for t in eq if t not in UNARY_ACCENTS)
    eq_flat = tuple(t for t in eq if t not in (r"\frac", "{", "}"))
    for ref in references:
        if eq == ref:
            continue
        if eq_nosign == tuple(t for t in ref if t not in SIGN_TOKENS):
            return "sign_mismatch"
        if eq_nodot == tuple(t for t in ref if t not in DOT_TOKENS):
            return "dot_derivative_mismatch"
        if eq_unframed == _strip_cmd_keep_arg(ref, FRAME_CMDS):
            return "boxed_frame_mismatch"
        if eq_noaccent == tuple(t for t in ref if t not in UNARY_ACCENTS):
            return "vector_or_accent_mismatch"
        if (r"\frac" in eq or r"\frac" in ref) and eq_flat == tuple(
            t for t in ref if t not in (r"\frac", "{", "}")
        ):
            return "denominator_grouping_error"
    return None


def lhs(tokens):
    """Identify the outer equality, ignoring indices such as the j=1 in a sum."""
    depth = 0
    for i, token in enumerate(tokens):
        if token in GROUPS:
            depth += 1
        elif token in GROUPS.values():
            depth -= 1
        elif token == "=" and depth == 0:
            return tokens[:i+1]
    return ()


def expressions(value):
    """Split parallel equations, never an operator continuation or a nested fraction."""
    text = value.strip()
    if not text:
        return []
    for left, right in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if text.startswith(left) and text.endswith(right):
            text = text[len(left) : -len(right)].strip()
            break
    stack, parts = [], []
    start = 0
    for match in TOKEN.finditer(text):
        tok = match[0]
        if tok in GROUPS:
            stack.append(GROUPS[tok])
        elif tok in GROUPS.values():
            if not stack or stack.pop() != tok:
                return []
        elif not stack and tok in (",", ";", r"\quad", r"\qquad"):
            following = text[match.end() :].lstrip()
            if (
                (
                    lhs(normalize(text[start : match.start()]))
                    or r"\approx" in text[start : match.start()]
                )
                and re.match(
                    r"(?:[a-zA-Z(]|\\(?:frac|dfrac|tfrac|left|gamma|sum)(?![A-Za-z])|-\\left\(\s*\\frac\{\\partial)", following
                )
                and lhs(normalize(following))
            ):
                parts.append(text[start : match.start()].strip().rstrip(",;"))
                start = match.end()
    if stack:
        return []
    parts.append(text[start:])
    return [normalize(part) for part in parts if part.strip()]


def validate(checks):
    if not isinstance(checks, list):
        raise ValueError("Expected a list of reference checks")
    labels, used = set(), set()
    for check in checks:
        if not isinstance(check, dict) or set(check) - {
            *FIELDS,
            "label",
            "count",
            "prefixes",
            "suffixes",
            "inline_label",
        }:
            raise ValueError("Invalid check or unknown field")
        label = check.get("label")
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise ValueError(f"Missing or repeated check label: {label}")
        labels.add(label)
        if type(check.get("inline_label", False)) is not bool:
            raise ValueError(f"{label}: inline_label must be boolean")
        count = check.get("count", 1)
        if type(count) is not int or count < 1 or not check.get("expected"):
            raise ValueError(
                f"{label}: provide expected expressions and a positive occurrence count"
            )
        for field in (*FIELDS, "prefixes", "suffixes"):
            values = check.get(field, [])
            if not isinstance(values, list) or any(
                not isinstance(s, str) or not normalize(s) for s in values
            ):
                raise ValueError(f"{label}: invalid {field}")
        good = {
            normalize(s) for key in ("expected", "variants") for s in check.get(key, [])
        }
        if any(
            expressions(s) != [normalize(s)]
            or normalize(s)[-1] in ("+", "-", "=", "/", "^", "_")
            for key in ("expected", "variants")
            for s in check.get(key, [])
        ):
            raise ValueError(
                f"{label}: use a complete, balanced expression per reference"
            )
        bad = {
            normalize(s) for key in ("wrong", "wrong_end") for s in check.get(key, [])
        }
        if good & (used | bad) or any(
            g[: len(normalize(p))] == normalize(p)
            for p in check.get("wrong_prefix", [])
            for g in good
        ):
            raise ValueError(f"{label}: duplicate or contradictory reference")
        used.update(good)


def label_text(value):
    """Normalize prose wrappers only for annotations explicitly allowed inside a formula."""
    text = re.sub(r"\\(?:text|mathrm)\{([^{}]*)\}", r" \1 ", value)
    text = re.sub(r"\\(?:quad|qquad)\b", " ", text)
    text = text.replace(r"\#", "#").replace(r"\&", "&")
    return " ".join(text.split())


def score(rows, checks):
    validate(checks)
    candidates, malformed = [], []
    if not isinstance(rows, list):
        raise ValueError("Expected a list of transcription blocks")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.get("kind") not in (
            "text",
            "math",
            "heading",
            "keep",
        ):
            raise ValueError(f"Invalid block {i}")
        if row["kind"] == "keep":
            continue
        if not isinstance(row.get("value"), str):
            raise ValueError(f"Invalid transcription in block {i}")
        pieces = expressions(row["value"])
        if not pieces:
            malformed.append(i)
        candidates.extend((i, eq) for eq in pieces)
    misses, wrong, evidence = [], [], []
    for check in checks:
        patterns = {
            key: [normalize(s) for s in check.get(key, [])]
            for key in (*FIELDS, "prefixes", "suffixes")
        }
        expected, variants, errors, review = [], [], [], []
        wrong_reasons = {}
        # Track unrecognized alternatives sharing an equation's left side.
        watch = patterns["watch"] or [
            left
            for p in patterns["expected"] + patterns["variants"]
            if (left := lhs(p))
        ]
        good_refs = patterns["expected"] + patterns["variants"]
        for i, eq in candidates:
            for prefix in patterns["prefixes"]:
                if eq[: len(prefix)] == prefix:
                    eq = eq[len(prefix) :]
                    break
            for suffix in patterns["suffixes"]:
                if eq[-len(suffix) :] == suffix:
                    eq = eq[: -len(suffix)]
                    break
            if eq in patterns["expected"]:
                expected.append(i)
            elif eq in patterns["variants"]:
                variants.append(i)
            elif (
                eq in patterns["wrong"]
                or any(eq[-len(p) :] == p for p in patterns["wrong_end"])
                or any(eq[: len(p)] == p for p in patterns["wrong_prefix"])
            ):
                errors.append(i)
                wrong_reasons.setdefault(str(i), []).append("explicit_wrong")
            elif (mutation := _classify_unlisted_mismatch(eq, good_refs)):
                errors.append(i)
                wrong_reasons.setdefault(str(i), []).append(mutation)
            elif any(eq[: len(p)] == p for p in watch):
                review.append(i)
        # A malformed duplicate must never let a clean occurrence mask the problem.
        for i in malformed:
            tokens = normalize(rows[i - 1]["value"])
            if any(
                tokens[j : j + len(p)] == p for p in watch for j in range(len(tokens))
            ):
                review.append(i)
        # An attached caption and its expression can share a block. Never use this
        # looser match for equations, and report it separately from exact matches.
        embedded = []
        if check.get("inline_label") and not (expected or variants):
            phrases = [label_text(s) for s in check["expected"] + check.get("variants", [])]
            for i, row in enumerate(rows, 1):
                if row["kind"] == "keep":
                    continue
                text = label_text(row["value"])
                if any(re.search(r"(?<![\w-])" + re.escape(s) + r"(?![\w-])", text) for s in phrases):
                    embedded.append(i)
            variants.extend(embedded)
        if errors:
            wrong.append(check["label"])
        found = len(expected) + len(variants)
        count = check.get("count", 1)
        if not found:
            misses.append(check["label"])
        if errors:
            status = "mixed" if found else "wrong"
        elif review or (found and found != count):
            status = "review"
        elif not found:
            status = "unmatched"
        else:
            status = "variant" if variants else "match"
        ids = sorted(set(expected + variants + errors + review))
        evidence.append(
            {
                "label": check["label"],
                "status": status,
                "expected_ids": expected,
                "variant_ids": variants,
                "embedded_ids": embedded,
                "wrong_ids": errors,
                "wrong_reasons": wrong_reasons,
                "review_ids": review,
                "required": count,
                "found": found,
                "source_blocks": {str(i): rows[i - 1]["value"] for i in ids},
            }
        )
    totals = Counter(e["status"] for e in evidence)
    return {
        "scorer_version": VERSION,
        "hits": len(checks) - len(misses),
        "checks": len(checks),
        "missed": misses,
        "wrong": wrong,
        "clean_hits": totals["match"] + totals["variant"],
        "strict_hits": totals["match"],
        "status_counts": dict(totals),
        "malformed_ids": malformed,
        "evidence": evidence,
        "equations": sum(r["kind"] == "math" for r in rows),
        "literal_math": sum(
            not latex("math", r["value"]) for r in rows if r["kind"] == "math"
        ),
    }


def check_source(refs, digest):
    if "_source_sha256" in refs and (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or refs["_source_sha256"] != digest
    ):
        raise ValueError("Reference sheet and source PDF hashes differ")


def evaluate(data, refs, page=None):
    """Score the final transcription rows, never a draft in place of verified rows."""
    if "pages" in data:
        sha_a = data.get("sha256")
        sha_b = data.get("source_sha256")
        if sha_a and sha_b and sha_a != sha_b:
            raise ValueError("Review bundle hashes disagree: sha256 != source_sha256")
        source_digest = sha_a or sha_b
        check_source(refs, source_digest)
        pages = data["pages"]
    else:
        if not page:
            raise ValueError("Specify --page for a standalone draft.json")
        if data.get("page", page) != page:
            raise ValueError("Draft page number does not match --page")
        sha_a = data.get("sha256")
        sha_b = data.get("source_sha256")
        if sha_a and sha_b and sha_a != sha_b:
            raise ValueError("Draft hashes disagree: sha256 != source_sha256")
        source_digest = sha_a or sha_b
        check_source(refs, source_digest)
        pages = {str(page): data}
    result = {}
    for n, checks in refs.items():
        if n == "_source_sha256" or (page is not None and n != str(page)):
            continue
        if not n.isdigit() or n not in pages or not checks:
            raise ValueError(f"Missing source page or checks: {n}")
        inspection = pages[n].get("inspection", {})
        result[n] = score(inspection.get("corrected_rows", pages[n]["rows"]), checks)
        if inspection.get("presentation") == "original":
            result[n]["scope"] = "withheld draft, not published transcription"
    if not result:
        raise ValueError("No checks for selected page")
    return {
        "scorer_version": VERSION,
        "pages": result,
        "source_sha256": source_digest,
        "unscored_pages": [n for n in pages if n not in result],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input", type=Path, help="Notebook review.json or sweep draft.json"
    )
    parser.add_argument("--checks", required=True, type=Path)
    parser.add_argument("--page", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = args.input.read_bytes()
    reference = args.checks.read_bytes()
    result = evaluate(json.loads(raw), json.loads(reference), args.page)
    result.update(
        input_digest=hashlib.sha256(raw).hexdigest(),
        checks_digest=hashlib.sha256(reference).hexdigest(),
    )
    payload = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    main()
