# SPDX-License-Identifier: MulanPSL-2.0
"""Small expression interpreter for closed, finite domains of signed 32-bit int.

No calls, declarations, preprocessor, conversions, assignment, implicit inputs
or evaluation of host code. Only decimal constants and explicit variables.
"""
from __future__ import annotations

import itertools
import math
import operator
import re

from .contract import Invalid, integer, items, obj, require

LOW, HIGH = -(2**31), 2**31 - 1
MAX_CASES = 131072
MAX_WORK = 8_000_000

BINARY = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "&": operator.and_, "|": operator.or_, "^": operator.xor,
    "==": operator.eq, "!=": operator.ne, "<": operator.lt, ">": operator.gt,
    "<=": operator.le, ">=": operator.ge,
}
UNARY = {"+": operator.pos, "-": operator.neg, "!": operator.not_, "~": operator.invert}
PRECEDENCE = {op: level for level, ops in enumerate(
    ("||", "&&", "|", "^", "&", "== !=", "< <= > >=", "<< >>", "+ -", "* / %"), 1)
              for op in ops.split()}
IDENT = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,62}")
TOKEN = re.compile(r"[0-9]+|[A-Za-z_][A-Za-z_0-9]*|&&|\|\||==|!=|<=|>=|<<|>>|[()+*/%<>?:!&|~^-]")


def checked(number):
    if not LOW <= number <= HIGH:
        raise Invalid("signed integer overflow")
    return int(number)


class Expression:
    def __init__(self, text, names):
        require(type(text) is str and 0 < len(text) <= 2048 and text.isascii(), "invalid expression")
        require(all(s not in text for s in ("++", "--", "//", "/*", "*/")), "unsupported token")
        tokens = []
        pos = 0
        while pos < len(text):
            if text[pos] in " \t\n\r":
                pos += 1
                continue
            token = TOKEN.match(text, pos)
            require(token, "unknown token at offset " + str(pos))
            tokens.append(token.group())
            pos = token.end()
        require(0 < len(tokens) <= 192, "invalid token count")
        self.cost = len(tokens)
        self._tokens = iter(tokens)
        self._next = next(self._tokens)
        self._names = names
        self.root = self._expression()
        require(self._next is None, "trailing expression tokens")

    def _take(self):
        current = self._next
        require(current is not None, "incomplete expression")
        self._next = next(self._tokens, None)
        return current

    def _expression(self, minimum=0):
        token = self._take()
        if token == "(":
            left = self._expression()
            require(self._take() == ")", "unclosed parenthesis")
        elif token in UNARY:
            left = ("unary", token, self._expression(11))
        elif token.isdecimal():
            require(token == "0" or not token.startswith("0"), "octal literals unsupported")
            left = ("literal", checked(int(token)))
        else:
            require(token in self._names, "unknown variable")
            left = ("var", token)
        while self._next in PRECEDENCE and PRECEDENCE[self._next] >= minimum:
            op = self._take()
            left = (op, left, self._expression(PRECEDENCE[op] + 1))
        if minimum == 0 and self._next == "?":
            self._take()
            yes = self._expression()
            require(self._take() == ":", "incomplete conditional")
            left = ("?", left, yes, self._expression())
        return left

    def __call__(self, values):
        return evaluate(self.root, values)


def evaluate(node, values):
    op = node[0]
    if op == "var":
        return values[node[1]]
    if op == "literal":
        return node[1]
    if op == "unary":
        return checked(UNARY[node[1]](evaluate(node[2], values)))
    left = evaluate(node[1], values)
    if op == "?":
        return evaluate(node[2] if left else node[3], values)
    if op == "&&":
        return int(bool(left) and bool(evaluate(node[2], values)))
    if op == "||":
        return int(bool(left) or bool(evaluate(node[2], values)))
    right = evaluate(node[2], values)
    if op in ("/", "%"):
        require(right != 0 and (left, right) != (LOW, -1), "undefined integer division")
        quotient = abs(left) // abs(right)
        if (left < 0) != (right < 0):
            quotient = -quotient
        return quotient if op == "/" else left - quotient * right
    if op in ("<<", ">>"):
        require(0 <= right < 32 and left >= 0, "undefined or implementation-defined shift")
        return checked(left << right if op == "<<" else left >> right)
    return checked(BINARY[op](left, right))


class Domain:
    def __init__(self, ranges):
        require(1 <= len(obj(ranges)) <= 6, "invalid number of variables")
        self.axes = {}
        for name in sorted(ranges):
            require(IDENT.fullmatch(name), "invalid variable name")
            ends = items(ranges[name], 2)
            require(len(ends) == 2, "two inclusive bounds required")
            lo, hi = (integer(v, LOW, HIGH) for v in ends)
            require(lo <= hi, "empty domain")
            self.axes[name] = range(lo, hi + 1)
        self.size = math.prod(map(len, self.axes.values()))
        require(self.size <= MAX_CASES, "domain too large")
        self.work = 0

    def compile(self, text):
        expression = Expression(text, self.axes)
        self.work += self.size * expression.cost
        require(self.work <= MAX_WORK, "computation budget exceeded")
        return expression

    def __iter__(self):
        for point in itertools.product(*self.axes.values()):
            yield dict(zip(self.axes, point))

    def validate(self, point):
        obj(point, self.axes)
        for name, axis in self.axes.items():
            require(integer(point[name], LOW, HIGH) in axis, "observation outside scope")


def difference(domain, before, after):
    """Keep the first witness but reject undefined arithmetic anywhere in scope."""
    first = None
    count = 0
    for point in domain:
        old, new = before(point), after(point)
        if old != new:
            count += 1
            if first is None:
                first = dict(input=point, before=old, after=new)
    return dict(differences=count, checked=domain.size, first=first)
