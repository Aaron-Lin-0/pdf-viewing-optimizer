"""Bounded notation checks. No symbolic execution or proposed rewrites."""

from fractions import Fraction
import re

from .localvault_notebook_score import normalize


_NUMBER = re.compile(r"(?:\\(?:d|t)?frac\{([0-9]{1,5})\}\{([0-9]{1,5})\}|([0-9]{1,5}))(?!\d)")
_STEP = re.compile(r"\\(?:Rightarrow|implies|Longrightarrow)\b")
_FRAME = re.compile(
    r"\\(?:stackrel|overset)\s*\{([A-Za-z]\s*\\(?:to|rightarrow)\s*[A-Za-z])\}\s*\{(\\[A-Za-z]+|[a-zA-Z])\}"
)


def _product(text):
    """Consume only small exact integer or fraction factors, never decimals."""
    text = text.strip()
    product = Fraction(1)
    for _ in range(8):
        match = _NUMBER.match(text)
        if not match or match[2] and int(match[2]) == 0:
            return None
        product *= Fraction(int(match[3])) if match[3] else Fraction(int(match[1]), int(match[2]))
        text = text[match.end() :].lstrip()
        if re.match(r"\\(?:cdot|times)\b", text):
            text = re.sub(r"^\\(?:cdot|times)\s*", "", text)
            if not text:
                return None
        elif _NUMBER.match(text):
            return None
        if not _NUMBER.match(text):
            return product, text
    return None


def inconsistent_scale(first, following):
    """Require an explicit implication and the same entire symbolic factor."""
    if max(len(first), len(following)) > 500 or not _STEP.match(following.strip()):
        return False
    step = _STEP.split(following.strip())[1]
    if first.count("=") != 1 or step.count("=") != 1:
        return False
    left, right = first.split("=")
    goal, tail = step.split("=")
    a, b, c = map(_product, (left, right, goal))
    if not a or not b or not c or a[1] or c[1] or not b[0]:
        return False
    # No additive tails, cancel commands, function calls or varying denominators.
    factor = b[1]
    if not re.fullmatch(r"[A-Za-z](?:_(?:\{[A-Za-z0-9]\}|[A-Za-z0-9]))?(?:\^\{[-+]?[0-9]*[A-Za-z0-9]\})?", factor):
        return False
    return factor == tail.strip() and a[0] != b[0] * c[0]


def frame_key(expr):
    """Only for finding candidates, never for scoring equivalence."""
    plain = _FRAME.sub(lambda m: m[2], expr)
    plain = re.sub(r"\\(?:vec|mathbf|boldsymbol)\s*\{(\\[A-Za-z]+|[A-Za-z])\}", r"\1", plain)
    return normalize(plain)


def differences(first, other):
    """Describe observable differences in paired readings without judging either."""
    result = []
    a, b = normalize(first), normalize(other)
    if [t for t in a if t in ("+", "-")] != [t for t in b if t in ("+", "-")]:
        result.append("additive signs")
    for label, pattern in (
        ("minus scope", r"-\s*(?:\\left\s*)?[(\[]|-\s*\\(?:d|t)?frac\b"),
        ("frame marks", r"\\(?:stackrel|overset)\s*\{[^{}]*\\(?:to|rightarrow)[^{}]*\}"),
        (
            "integral bounds",
            r"\\(?:i+nt|oint)(?![A-Za-z])(?:\s*\\limits)?(?:\s*[_^]\s*(?:\{[^{}]*\}|[A-Za-z0-9]))*",
        ),
        ("cancellation", r"\\(?:cancel|bcancel|xcancel|cancelto)\b"),
        ("vector marks", r"\\(?:vec|mathbf|boldsymbol|hat|overrightarrow)\b"),
        ("derivatives", r"\\d{1,3}ot\b|\\prime\b|['′]"),
    ):

        def marks(s):
            return [normalize(t) for t in re.findall(pattern, s)]

        if marks(first) != marks(other):
            result.append(label)
    return result
