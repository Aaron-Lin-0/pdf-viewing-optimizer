"""Bounded algebra and engineering consistency checks on a subset of LaTeX.

All input is tokenized. No Python, CAS or TeX evaluation of raw OCR.
"""
from dataclasses import dataclass
from fractions import Fraction as F
import math
import re


class Unsupported(ValueError):
    pass


# Sparse polynomials with rational coefficients. Keys are sorted variable tuples.
ONE = {(): F(1)}


def combine(a, b, multiply=False):
    out = {}
    if multiply:
        if len(a)*len(b) > 1024:
            raise Unsupported("expression expansion limit")
        terms = ((tuple(sorted(x+y)), u*v) for x, u in a.items() for y, v in b.items())
    else:
        terms = (*a.items(), *b.items())
    for k, v in terms:
        if len(k) > 32 or len(out) > 128 or max(v.numerator.bit_length(), v.denominator.bit_length()) > 1024:
            raise Unsupported("polynomial limit")
        out[k] = out.get(k, 0) + v
    return {k: v for k, v in out.items() if v}


def mul(a, b):
    return combine(a, b, True)


def diff(p, var):
    return {tuple(sorted(k[:k.index(var)]+k[k.index(var)+1:])): v*k.count(var)
            for k, v in p.items() if var in k}


@dataclass
class Rational:
    top: dict
    bottom: dict

    def __mul__(self, other):
        return Rational(mul(self.top, other.top), mul(self.bottom, other.bottom))

    def __add__(self, other):
        return Rational(combine(mul(self.top, other.bottom), mul(other.top, self.bottom)),
                        mul(self.bottom, other.bottom))

    def minus(self, other):
        return self + other * constant(-1)

    def reciprocal(self):
        if not self.top:
            raise Unsupported("zero denominator")
        return Rational(self.bottom, self.top)

    def derivative(self, var):
        a = Rational(diff(self.top, var), self.bottom)
        b = Rational(mul(self.top, diff(self.bottom, var)), mul(self.bottom, self.bottom))
        return a.minus(b)

    def value(self, values):
        def calc(poly):
            return sum((c*math.prod(values[s] for s in k) for k, c in poly.items()), F(0))
        return calc(self.top)/calc(self.bottom)


def constant(n):
    return Rational({(): F(n)} if n else {}, ONE)


def proportional(a, b):
    # Equalities multiplied by nonzero constants have the same numerator zeros.
    if a.keys() != b.keys():
        return False
    if not a:
        return True
    first = next(iter(a))
    return all(a[k]*b[first] == b[k]*a[first] for k in a)


# SI exponents: mass, length, time, current, temperature, amount.
ZERO = (0,)*6
BASE = {
    "1": ZERO, "kg": (1,0,0,0,0,0), "m": (0,1,0,0,0,0), "s": (0,0,1,0,0,0),
    "A": (0,0,0,1,0,0), "K": (0,0,0,0,1,0), "mol": (0,0,0,0,0,1),
    "N": (1,1,-2,0,0,0), "Pa": (1,-1,-2,0,0,0), "J": (1,2,-2,0,0,0),
    "W": (1,2,-3,0,0,0), "Hz": (0,0,-1,0,0,0), "V": (1,2,-3,-1,0,0),
    "rad": ZERO, "speed": (0,1,-1,0,0,0),
}
SCALES = {"km": ("m", 1000), "cm": ("m", F(1,100)), "mm": ("m", F(1,1000)),
          "g": ("kg", F(1,1000)), "kN": ("N", 1000), "kPa": ("Pa", 1000),
          "MPa": ("Pa", 1000000), "hr": ("s", 3600), "h": ("s", 3600),
          "ft": ("m", F("0.3048")), "sec": ("s", 1), "kph": ("speed", F(5,18)),
    "min": ("s", 60), "kW": ("W", 1000), "kJ": ("J", 1000)}


def dimensions(a, b, factor=1):
    if a is None or b is None:
        return None
    return tuple(x+factor*y for x, y in zip(a, b))


def unit(text):
    text = re.sub(r"\s*([*/^])\s*", r"\1", text.strip().replace("·", "*"))
    text = re.sub(r"\s+", "*", text.replace("{", "").replace("}", ""))
    d, scale, sign = ZERO, F(1), 1
    if len(text) > 80:
        raise Unsupported("unit too long")
    for part in re.split(r"([*/])", text):
        if part in ("*", "/"):
            sign = -1 if part == "/" else 1
            continue
        m = re.fullmatch(r"([A-Za-z]+|1)(?:\^(-?\d))?", part)
        if not m:
            raise Unsupported("unsupported unit")
        name, k = SCALES.get(m[1], (m[1], 1))
        if name not in BASE:
            raise Unsupported(f"unknown unit {name}")
        power = sign*int(m[2] or 1)
        scale *= F(k)**power
        d = dimensions(d, BASE[name], power)
    return d, scale


SYMBOL = r"(?:\\[a-zA-Z]+|[a-zA-Z])(?:_(?:\{(?:\\[a-zA-Z]+|[a-zA-Z0-9])+[ 0-9]*\}|\\[a-zA-Z]+|[a-zA-Z0-9]))?"
GREEK = set("alpha beta gamma delta epsilon theta mu nu xi pi rho sigma tau phi psi omega Delta Gamma Pi Omega Phi Psi varphi eta kappa lambda zeta".split())
TOKEN = re.compile(r"\d+(?:\.\d+)?|" + SYMBOL + r"|[^\s]")
UNIT = re.compile(r"\\(?:text|mathrm)\{([a-zA-Z0-9 /.*^{}-]+?)\}(?!\})")
QUANTITY = re.compile(r"([+-]?\d{1,12}(?:\.\d{1,12})?)\s*(.*)")


def canon(s):
    return s.replace("_{", "_").replace("}", "")


def clean(s):
    s = re.sub(r"\\q?quad\s*\\text\{(?:for |where |at |is |which |\\?text|\\?\()[^{}]*\}\s*$", "", s)
    s = re.sub(r"\\(?:left|right|displaystyle|quad|qquad)\b|\\[,;! ]", "", s)
    s = re.sub(r"\\(?:dfrac|tfrac)\b", r"\\frac", s)
    s = re.sub(r"\\(?:times|cdot)\b", "*", s)
    s = re.sub(r"\\(?:vec|hat|mathbf|overrightarrow)\s*\{("+SYMBOL+r")\}", r"\1", s)
    s = re.sub(r"\\(?:vec|hat)\s*([A-Za-z])", r"\1", s)
    s = re.sub(r"\\text\{\s*\([^{}]*\)\s*\}\s*$", "", s)
    return s.replace("−", "-").replace("×", "*").strip()


def quantity(text):
    m = QUANTITY.fullmatch(text.strip())
    if not m:
        return None
    tail = m[2].strip()
    if not tail:
        return F(m[1]), None
    wrapped = UNIT.fullmatch(tail)
    try:
        dim, scale = unit(wrapped[1] if wrapped else tail)
        return F(m[1])*scale, dim
    except Unsupported:
        return None


def variable(s):
    return bool(re.fullmatch(SYMBOL, s) and (not s.startswith("\\") or s[1:].split("_")[0] in GREEK))


# Scalar quotient notation is a single unknown, not a product like d*p/d*x.
# Operator-only forms and mixed derivatives need a separate product rule.
PARTIAL = re.compile(
    r"\\frac\s*\{\s*\\partial\b\s*(?:\^(\{2\}|2))?\s*("+SYMBOL+r")\s*\}"
    r"\s*\{\s*\\partial\b\s*("+SYMBOL+r")\s*(?:\^(\{2\}|2))?\s*\}"
)


def derivative_key(match):
    if bool(match[1]) != bool(match[4]):
        raise Unsupported("inconsistent partial derivative order")
    return f"partial:{2 if match[1] else 1}:{canon(match[2])}:{canon(match[3])}"


class Parser:
    def __init__(self, text, units, issues):
        self.units, self.issues, self.symbols = units, issues, set()
        self.special = {}

        def convert(m):
            dim, scale = unit(m[1])
            token = chr(0xe000+len(self.special))
            self.special[token] = constant(scale), dim
            return token

        if len(text) > 600 or re.search(r"[\ue000-\uf8ff]", text):
            raise Unsupported("expression limit")
        def trig(m):
            name = m[1]+"("+m[3]+")"
            token = chr(0xe000+len(self.special))
            self.special[token] = Rational({(name,): F(1)}, ONE), ZERO
            self.symbols.add(name)
            return token+(m[2] or "")

        def partial(m):
            name = derivative_key(m)
            token = chr(0xe000+len(self.special))
            dim = dimensions(units.get(canon(m[2])), units.get(canon(m[3])), -2 if m[1] else -1)
            self.special[token] = Rational({(name,): F(1)}, ONE), dim
            self.symbols.add(name)
            return token

        text = PARTIAL.sub(partial, text)
        text = re.sub(r"\\(sin|cos|tan)\b(\^(?:\d|\{\d\}))?\s*("+SYMBOL+r")", trig, text)
        self.tokens = TOKEN.findall(UNIT.sub(convert, text))
        if not self.tokens or len(self.tokens) > 120:
            raise Unsupported("missing or long expression")
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ""

    def take(self):
        tok = self.peek()
        if not tok:
            raise Unsupported("missing operand")
        self.pos += 1
        return tok

    def atom(self, depth=0, power=True):
        if depth > 14:
            raise Unsupported("nesting limit")
        tok = self.take()
        if tok in ("(", "{", "["):
            v, d = self.sum(depth+1)
            if self.take() != {"(": ")", "{": "}", "[": "]"}[tok]:
                raise Unsupported("mismatched grouping")
        elif tok == r"\frac":
            if self.peek().isdigit() and len(self.peek()) == 2:
                a, b = self.take()
                v, d = constant(int(a))*constant(int(b)).reciprocal(), ZERO
            else:
                a, da = self.atom(depth+1, False)
                b, db = self.atom(depth+1, False)
                v, d = a*b.reciprocal(), dimensions(da, db, -1)
        elif tok in self.special:
            v, d = self.special[tok]
        elif tok[0].isdigit() and len(tok) <= 24:
            v, d = constant(F(tok)), ZERO
        elif variable(tok):
            name = canon(tok)
            self.symbols.add(name)
            v = Rational({(name,): F(1)}, ONE)
            d = ZERO if name == r"\pi" else self.units.get(name, self.units.get(name.split("_")[0]))
        else:
            raise Unsupported(f"unsupported token {tok[:24]}")
        if power and self.peek() == "^":
            self.take()
            grouped = self.peek() == "{"
            if grouped:
                self.take()
            negative = self.peek() == "-"
            if negative:
                self.take()
            n = self.take()
            if not n.isdigit() or len(n) != 1 or (grouped and self.take() != "}"):
                raise Unsupported("unsupported exponent")
            exponent = int(n)*(-1 if negative else 1)
            factor = v.reciprocal() if negative else v
            v = constant(1)
            for _ in range(abs(exponent)):
                v = v*factor
            d = dimensions(ZERO, d, exponent)
        return v, d

    def product(self, depth):
        sign = 1
        if self.peek() in ("-", "+"):
            sign = -1 if self.take() == "-" else 1
        v, d = self.atom(depth)
        v = v*constant(sign)
        while self.peek() not in ("", "+", "-", ")", "}", "]"):
            op = self.take() if self.peek() in ("*", "/") else "*"
            other, dim = self.atom(depth)
            v = v*(other.reciprocal() if op == "/" else other)
            d = dimensions(d, dim, -1 if op == "/" else 1)
        return v, d

    def sum(self, depth):
        v, d = self.product(depth)
        while self.peek() in ("+", "-"):
            op = self.take()
            other, dim = self.product(depth)
            if d is not None and dim is not None and d != dim and v.top and other.top:
                self.issues.append("Added or subtracted terms have incompatible dimensions.")
            if not v.top:
                d = dim
            elif other.top and dim is None:
                d = None
            v = v+other if op == "+" else v.minus(other)
        return v, d

    def parse(self):
        v, d = self.sum(0)
        if self.peek():
            raise Unsupported("unexpected trailing tokens")
        return v, d


def integral(lhs, rhs, units, issues):
    match = re.fullmatch(r"\\int\s*(.*?)\s*d\s*([a-zA-Z])", lhs)
    if not match:
        raise Unsupported("unsupported integral")
    integrand, _ = Parser(match[1], units, issues).parse()
    result, _ = Parser(rhs, units, issues).parse()
    if result.derivative(match[2]).minus(integrand).top:
        issues.append("Differentiating the proposed antiderivative does not recover the integrand.")


def notation(texts):
    forms = {}
    for i, text in enumerate(texts, 1):
        s = clean(text)
        for token in TOKEN.findall(s):
            if variable(token):
                name = canon(token)
                forms.setdefault(name, set()).add(i)
    alerts = {}
    for name, ids in forms.items():
        if "_" not in name:
            continue
        base, sub = name.split("_", 1)
        variants = {base} if sub in ("0", "o", "O") else set()
        if sub in ("l", "I", "1", "0", "o", "O"):
            variants.update(base+"_"+c for c in ("1lI" if sub in "1lI" else "0oO"))
        for other in variants & forms.keys() - {name}:
            if name > other and "_" in other:
                continue
            for a in ids:
                for b in (a-1, a+1):
                    if b in forms[other] and b not in ids and a not in forms[other]:
                        alerts.setdefault(max(a,b), []).append(f"Check symbol continuity: {name} and {other}.")
    for i, (a, b) in enumerate(zip(texts, texts[1:]), 2):
        for x, y in ((a, b), (b, a)):
            for mark, sym in re.findall(r"\\(vec|hat|mathbf|overrightarrow|dot|ddot|dddot|bar|overline|tilde|widetilde)\s*\{?([A-Za-z])", x):
                if re.search(r"(?<![\\A-Za-z])"+sym+r"(?![a-zA-Z])", y) and not re.search(
                        r"\\(?:vec|hat|mathbf|overrightarrow|dot|ddot|dddot|bar|overline|tilde|widetilde)\s*\{?"+sym, y):
                    if mark in ("dot", "ddot", "dddot"):
                        msg = f"Check {sym}: dot-derivative notation changes."
                    elif mark in ("bar", "overline", "tilde", "widetilde"):
                        msg = f"Check {sym}: accent/bar/tilde notation changes."
                    else:
                        msg = f"Check {sym}: vector or unit-vector notation changes."
                    alerts.setdefault(i, []).append(msg)
        # Coordinate-frame superscript continuity on vectors/accented symbols (skip numeric powers)
        frame_pat = re.compile(
            r"\\(?:vec|hat|mathbf|overrightarrow|boldsymbol)\s*\{?([A-Za-z])\}?"
            r"(?:_(?:[A-Za-z0-9]|\{[A-Za-z0-9]+\}))?\s*\^\s*(?:\{([A-Z](?:/[A-Z0-9]+)?|\([A-Z]\)|\\mathcal\{[A-Z]\})\}|([A-Z]))(?![a-zA-Z0-9])"
        )
        frames_a = {sym: (f1 or f2) for sym, f1, f2 in frame_pat.findall(a)}
        frames_b = {sym: (f1 or f2) for sym, f1, f2 in frame_pat.findall(b)}
        for sym in frames_a.keys() & frames_b.keys():
            if frames_a[sym] != frames_b[sym]:
                alerts.setdefault(i, []).append(
                    f"Check {sym}: coordinate frame superscript changes ({frames_a[sym]} vs {frames_b[sym]})."
                )
        for sym in frames_a.keys() ^ frames_b.keys():
            other = b if sym in frames_a else a
            if re.search(r"\\(?:vec|hat|mathbf|overrightarrow|boldsymbol)\s*\{?" + sym + r"\b", other):
                alerts.setdefault(i, []).append(
                    f"Check {sym}: coordinate frame superscript added or dropped."
                )
    return alerts


def declarations(text, overrides):
    """Use explicit definitions, never assume a letter has a unique physical meaning."""
    quantities = {"velocity potential": "m^2/s", "pressure": "Pa", "velocity": "m/s",
                  "speed": "m/s", "density": "kg/m^3", "acceleration": "m/s^2",
                  "force": "N", "length": "m", "mass": "kg", "time": "s", "area": "m^2",
                  "mass flow rate": "kg/s", "volume": "m^3", "energy": "J", "power": "W"}
    pattern = (r"(?<![a-zA-Z_])\$?(" + SYMBOL + r")\$?\s+(?:is|denotes|represents)\s+"
               r"(?:(?:the|a|an)\s+)?(" + "|".join(quantities) + r")\b")
    inferred = {}
    for key, quantity_name in re.findall(pattern, text):
        inferred[key] = quantities[quantity_name]
    return {**inferred, **(overrides or {})}


def load_units(path):
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text("utf8")) if path else {}
    if not isinstance(data, dict):
        raise ValueError("Supply a JSON object of symbol to unit mappings.")
    analyze([], data)
    return data


def check_conversion(text, issues):
    parts = re.split(r"\\(?:rightarrow|to)\b|→", text)
    if len(parts) != 2:
        return False
    left, right = parts[0].split("=")[-1].strip(), parts[1].strip()
    if right.startswith(r"\boxed{") and right.endswith("}"):
        right = right[7:-1]
    a, b = quantity(left), quantity(right)
    if not a or not b or a[1] is None or b[1] is None:
        return False
    if a[1] != b[1]:
        issues.append("Conversion changes physical dimension.")
    else:
        digits = QUANTITY.fullmatch(right)[1]
        places = len(digits.partition(".")[2])
        tail = right[len(digits):].strip()
        label = UNIT.fullmatch(tail)
        tolerance = F(1,2*10**places)*unit(label[1] if label else tail)[1]
        if abs(a[0]-b[0]) > tolerance:
            issues.append("Converted value differs beyond rounding to the displayed precision.")
    return True


def analyze(texts, declarations=None):
    """Analyze independent equations and explicit continuations in one page."""
    units, values, definitions = {}, {}, {}
    for key, value in (declarations or {}).items():
        if not isinstance(key, str) or not variable(key) or not isinstance(value, str):
            raise ValueError("Use single symbols and unit strings in the units file.")
        units[canon(key)] = unit(value)[0]
    alerts = notation(texts)
    result = []
    prior = None
    for i, expr in enumerate(texts, 1):
        issues = alerts.get(i, [])
        row = {"equation": i, "expression": expr, "checks": [], "issues": issues}
        result.append(row)
        try:
            text = clean(expr)
            # Compare components only along a single explicit Cartesian axis.
            axes = set(re.findall(r"\\hat\s*\{([ijk])\}", expr))
            if len(axes) == 1 and len(re.findall(r"\\hat\b", expr)) == 1:
                suffix = r"\\hat\s*\{[ijk]\}\s*$"
                if re.search(suffix, expr) and len(re.findall(r"\\text\{[^{}]+\}", expr)) == 1:
                    text = clean(re.sub(suffix, "", expr))
                    row["checks"].append("scalar component along "+next(iter(axes)))
            if check_conversion(text, issues):
                row["checks"].append("unit conversion")
                row["status"] = "review" if issues else "analyzed"
                prior = None
                continue
            text = re.sub(r"^\\(?:Rightarrow|Longrightarrow|implies)\s*", "", text)
            if re.search(r"\\q?quad\b", expr) and all("=" in part for part in re.split(r"\\q?quad\b", expr)):
                raise Unsupported("separate equations in one display")
            if text.startswith(r"\boxed{") and text.endswith("}"):
                text = text[7:-1].strip()
            if text.startswith("=") and prior:
                right, _ = Parser(text[1:], units, issues).parse()
                row["checks"].append("continuation")
                if prior["right"].minus(right).top:
                    issues.append("Continuation differs from the preceding expression. Check powers or substitutions.")
                prior["right"] = right
                row["status"] = "review" if issues else "analyzed"
                continue
            if m := re.fullmatch(r"\\frac\{d([a-zA-Z])\}\{d([a-zA-Z])\}\s*=\s*(.+)", text.split(r"\Rightarrow")[-1].strip()):
                terms = m[3].split("=")
                if any(re.search(r"[a-zA-Z0-9]\([a-zA-Z]\)", t) for t in terms):
                    raise Unsupported("function in a derivative")
                right = Parser(terms[0], units, issues).parse()[0]
                for part in terms[1:]:
                    simplified = Parser(part, units, issues).parse()[0]
                    row["checks"].append("derivative simplification")
                    if right.minus(simplified).top:
                        issues.append("Derivative step differs algebraically. Check signs and powers.")
                    right = simplified
                prior = dict(right=right, derivative=(m[1], m[2]))
                row["checks"].append("derivative recorded")
                row["status"] = "review" if issues else ("analyzed" if len(terms) > 1 else "unresolved")
                continue
            if m := re.fullmatch(r"([A-Za-z])\(([A-Za-z])\)\s*=\s*([^=]+)", text):
                if prior and prior.get("derivative") == (m[1], m[2]):
                    right = Parser(m[3], units, issues).parse()[0]
                    row["checks"].append("derivative to integral")
                    if right.derivative(m[2]).minus(prior["right"]).top:
                        issues.append("Differentiation does not recover the previous derivative. Check powers and signs.")
                    prior = dict(right=right)
                    row["status"] = "review" if issues else "analyzed"
                    continue
                # A function definition can precede a line beginning with "=".
                prior = dict(right=Parser(m[3], units, issues).parse()[0])
                row["checks"].append("function recorded")
                row["status"] = "review" if issues else "unresolved"
                continue
            if re.search(r"\\frac\{d[A-Za-z]\}\{d[A-Za-z]\}|[A-Za-z]\([a-zA-Z]\)", text):
                raise Unsupported("differential or function notation")
            if r"\Rightarrow" in text and len(set(re.findall(SYMBOL, text))) > 20:
                raise Unsupported("long derivation")
            if len(text) > 1200:
                raise Unsupported("expression limit")
            previous = None
            for step in re.split(r"\\(?:Rightarrow|Longrightarrow|implies)\b|⇒", text):
                parts = [t.strip() for t in step.split("=")]
                if len(parts) < 2 or not all(parts):
                    raise Unsupported("requires a complete equality")
                if len(parts) == 2 and parts[1].startswith(r"\int"):
                    if not re.fullmatch(r"\\int\s*[^_^].*d\s*[A-Za-z]", parts[1]):
                        raise Unsupported("unsupported integral or bounds")
                    if name_match := re.fullmatch(SYMBOL, parts[0]):
                        prior = None
                        definitions[canon(name_match[0])] = parts[1]
                        row["checks"].append("integral recorded")
                        continue
                if parts[0].startswith(r"\int"):
                    prior = None
                    integral(parts[0], parts[1], units, issues)
                    row["checks"].append("antiderivative")
                    continue
                name = canon(parts[0]) if variable(parts[0]) else None
                q = quantity(parts[1]) if name and len(parts) == 2 else None
                if q and q[1] is not None:
                    if name in units and units[name] != q[1]:
                        issues.append(f"{name} changes dimension.")
                    units[name] = q[1]
                    row["checks"].append("unit assignment")
                expressions, symbols = [], set()
                quotient = PARTIAL.fullmatch(parts[0])
                derivative = derivative_key(quotient) if quotient else None
                for pos, part in enumerate(parts):
                    if pos == 1 and q and q[1] is not None:
                        expressions.append((constant(q[0]), q[1]))
                    else:
                        parser = Parser(part, units, issues)
                        expressions.append(parser.parse())
                        symbols.update(parser.symbols)
                for j, ((left, ld), (right, rd)) in enumerate(zip(expressions, expressions[1:])):
                    if ld is not None and rd is not None and left.top and right.top:
                        row["checks"].append("dimensions")
                        if ld != rd and not (q and q[1] is None):
                            issues.append("The two sides have incompatible dimensions.")
                    residual = left.minus(right)
                    if j == 0 and previous is not None:
                        row["checks"].append("rearrangement")
                        if not proportional(previous, residual.top):
                            issues.append("Rearrangement changes the equation numerator. Check signs and factors.")
                    if j == 0:
                        previous = residual.top
                    if not residual.top:
                        row["checks"].append("algebraic identity")
                    if j and residual.top and not variable(parts[j+1]):
                        try:
                            residual.value(values)
                        except KeyError:
                            row["checks"].append("algebraic identity")
                            if residual.top:
                                issues.append("Chained expressions are not identically equal. Check substitutions.")
                    if name and j == 0 and isinstance(definitions.get(name), str):
                        integral(definitions.pop(name), parts[1], units, issues)
                        row["checks"].append("antiderivative")
                    if name and j == 0 and name in definitions and q:
                        try:
                            expected = definitions[name].value(values)
                            row["checks"].append("substitution")
                            if not math.isclose(expected, q[0], rel_tol=1e-6, abs_tol=1e-10):
                                issues.append(f"Substitution for {name} gives {float(expected):.8g} in base units.")
                        except KeyError:
                            pass
                    if residual.top and not (name and q and j == 0):
                        try:
                            error = residual.value(values)
                            row["checks"].append("numerical equality")
                            if error and not math.isclose(left.value(values), right.value(values), rel_tol=1e-6, abs_tol=1e-10):
                                issues.append("Numerical substitution disagrees with the equality.")
                        except KeyError:
                            pass
                if derivative and prior and prior.get("gradient") == derivative:
                    row["checks"].append("adjacent gradient signs")
                    old, new = prior["gradient_rhs"], expressions[1][0]
                    if old.top and not (old+new).top:
                        issues.append("The same partial derivative has opposite signs on adjacent lines. "
                                      "Check for a dropped minus or reversed coordinate.")
                if (previous is not None and len(parts) == 2 and prior and len(symbols) >= 2
                        and prior.get("symbols") == symbols and name and prior.get("name") != name
                        and "numerator" in prior and not q):
                    row["checks"].append("adjacent rearrangement")
                    if not proportional(prior["numerator"], previous):
                        issues.append("Adjacent equations use the same symbols but are not simple rearrangements.")
                prior = dict(right=expressions[-1][0], symbols=symbols, name=name, numerator=previous,
                             gradient=derivative, gradient_rhs=expressions[1][0])
                if name and q:
                    values[name] = q[0]
                elif name and len(parts) == 2 and not symbols - {name} and not any(
                        name in term for poly in (expressions[1][0].top, expressions[1][0].bottom) for term in poly):
                    values[name] = expressions[1][0].value({})
                    if expressions[1][1] is not None:
                        units[name] = expressions[1][1]
                elif name and len(parts) == 2:
                    definitions[name] = expressions[-1][0]
                    values.pop(name, None)
                    if expressions[-1][1] is not None:
                        units.setdefault(name, expressions[-1][1])
                if not row["checks"]:
                    row["checks"].append("parsed only")
            row["checks"] = list(dict.fromkeys(row["checks"]))
            if len(row["checks"]) > 1 and "parsed only" in row["checks"]:
                row["checks"].remove("parsed only")
            row["status"] = "review" if issues else ("unresolved" if row["checks"] in (
                ["parsed only"], ["integral recorded"]) else "analyzed")
        except (Unsupported, ArithmeticError, ValueError, RecursionError) as exc:
            prior = None
            row["status"] = "unsupported"
            row["reason"] = str(exc)
            if "inconsistent partial derivative order" in str(exc):
                issues.append("Partial derivative order differs between numerator and denominator.")
        row["issues"] = list(dict.fromkeys(issues))
    return result
