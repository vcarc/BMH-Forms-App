"""A small evaluator for the GitHub Actions expression subset the workflows in this repository use.

Supported: string ('' escapes a quote), number, true/false/null literals; || && ! == != and parentheses; context access with dots, [index], ['key'] and .*;
the functions contains(), fromJSON(), format(), success(), failure(), cancelled() and always(). Anything else raises ExpressionError: the evaluator never guesses.
Like GitHub: && and || short-circuit (the unused side is parsed but never evaluated, so fromJSON('') or a missing property there is harmless), a missing context key is
null, property names and string comparisons ignore case, format() rejects unbalanced braces and out-of-range indexes, and a job or step `if` without a status function
runs only while success() is true (see runs() and job_runs()).
"""
import json
import math
import re


class ExpressionError(Exception):
    pass


TOKEN = re.compile(r"""\s*(?:
    (?P<number>-?\d+(?:\.\d+)?)(?![\w.])
  | (?P<string>'(?:[^']|'')*')
  | (?P<op>\|\||&&|==|!=|[!()\[\],.*])
  | (?P<name>[A-Za-z_][A-Za-z0-9_-]*)
)""", re.X)


def tokenize(text):
    tokens, position = [], 0
    while text[position:].strip():
        match = TOKEN.match(text, position)
        if not match:
            raise ExpressionError(f"unsupported syntax at {text[position:].strip()[:20]!r} in {text!r}")
        position = match.end()
        kind = match.lastgroup
        value = match.group(kind)
        if kind == "string":
            value = value[1:-1].replace("''", "'")
        elif kind == "number":
            value = float(value)
        tokens.append((kind, value))
    return tokens


def truthy(value):
    if isinstance(value, (list, dict)):
        return True
    return not (value in (None, False, 0, "") or (isinstance(value, float) and math.isnan(value)))


def to_number(value):
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        if value.strip() == "":
            return 0.0
        try:
            return float(value)
        except ValueError:
            return math.nan
    raise ExpressionError("cannot compare an object or an array")


def loose_equal(left, right):
    for side in (left, right):
        if isinstance(side, (list, dict)):
            raise ExpressionError("cannot compare an object or an array")
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()
    if left is None and right is None:
        return True
    if type(left) is type(right):
        return left == right
    return to_number(left) == to_number(right)


def to_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return str(int(value)) if value == int(value) else str(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


class Parser:
    def __init__(self, text, context, status):
        self.tokens, self.index = tokenize(text), 0
        self.context, self.status, self.text = context, status, text
        self.live = True  # False while parsing the side of && or || that GitHub would not evaluate

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else (None, None)

    def take(self, kind=None, value=None):
        token = self.peek()
        if token[0] is None or (kind and token[0] != kind) or (value is not None and token[1] != value):
            raise ExpressionError(f"unexpected {token[1]!r} in {self.text!r}")
        self.index += 1
        return token

    def at(self, value):
        return self.peek() == ("op", value)

    def parse(self):
        value = self.or_()
        if self.peek()[0] is not None:
            raise ExpressionError(f"unexpected {self.peek()[1]!r} in {self.text!r}")
        return value

    def or_(self):
        value = self.and_()
        while self.at("||"):
            self.take()
            right = self.unevaluated(self.and_, truthy(value))
            value = value if truthy(value) else right
        return value

    def and_(self):
        value = self.equality()
        while self.at("&&"):
            self.take()
            right = self.unevaluated(self.equality, not truthy(value))
            value = right if truthy(value) else value
        return value

    def unevaluated(self, parse, skip):
        """Parse one operand; when `skip` is true it is only checked for syntax, never evaluated."""
        before, self.live = self.live, self.live and not skip
        try:
            return parse()
        finally:
            self.live = before

    def equality(self):
        value = self.unary()
        while self.at("==") or self.at("!="):
            operator = self.take()[1]
            right = self.unary()
            equal = loose_equal(value, right)
            value = equal if operator == "==" else not equal
        return value

    def unary(self):
        if self.at("!"):
            self.take()
            return not truthy(self.unary())
        return self.postfix()

    def postfix(self):
        value = self.primary()
        while True:
            if self.at("."):
                self.take()
                if self.at("*"):
                    self.take()
                    if self.live and not isinstance(value, dict):
                        raise ExpressionError("'.*' needs an object")
                    value = list(value.values()) if self.live else None
                else:
                    value = self.member(value, self.take("name")[1])
            elif self.at("["):
                self.take()
                key = self.or_()
                self.take("op", "]")
                value = self.member(value, key)
            else:
                return value

    def member(self, value, key):
        if not self.live:
            return None
        if isinstance(value, list) and isinstance(key, str):  # after .*: take the property of every element
            return [lookup(item, key) if isinstance(item, dict) else None for item in value]
        if isinstance(value, dict):
            return lookup(value, key)
        if isinstance(value, list) and isinstance(key, float):
            return value[int(key)] if 0 <= int(key) < len(value) else None
        if value is None:
            return None
        raise ExpressionError(f"cannot read {key!r} of {value!r}")

    def primary(self):
        kind, value = self.take()
        if kind in ("number", "string"):
            return value
        if kind == "op" and value == "(":
            inner = self.or_()
            self.take("op", ")")
            return inner
        if kind != "name":
            raise ExpressionError(f"unexpected {value!r} in {self.text!r}")
        if value in ("true", "false"):
            return value == "true"
        if value == "null":
            return None
        if self.at("("):
            self.take()
            arguments = []
            while not self.at(")"):
                arguments.append(self.or_())
                if self.at(","):
                    self.take()
            self.take("op", ")")
            return self.call(value, arguments)
        if not self.live:
            return None
        if not any(name.casefold() == value.casefold() for name in self.context):
            raise ExpressionError(f"unknown context {value!r} in {self.text!r}")
        return lookup(self.context, value)

    def call(self, name, arguments):
        known = {"success": 0, "failure": 0, "cancelled": 0, "always": 0, "fromJSON": 1, "contains": 2, "format": None}
        if name not in known or (known[name] is not None and len(arguments) != known[name]) or (name == "format" and not arguments):
            raise ExpressionError(f"unsupported function {name}({len(arguments)} arguments) in {self.text!r}")
        if not self.live:
            return None
        if name == "always":
            return True
        if name in ("success", "failure", "cancelled"):
            return self.status == name
        if name == "fromJSON":
            try:
                return json.loads(arguments[0])
            except (TypeError, ValueError) as error:
                raise ExpressionError(f"fromJSON({arguments[0]!r}) is not valid JSON") from error
        if name == "contains":
            search, item = arguments
            if isinstance(search, list):
                return any(loose_equal(element, item) for element in search)
            return to_text(item).casefold() in to_text(search).casefold()
        template, values = to_text(arguments[0]), arguments[1:]

        def fill(match):
            if match.group(0) in ("{{", "}}"):
                return match.group(0)[0]
            if int(match.group(1)) >= len(values):
                raise ExpressionError(f"format index {match.group(1)} is out of range in {template!r}")
            return to_text(values[int(match.group(1))])
        result = re.sub(r"\{\{|\}\}|\{(\d+)\}", fill, template)
        leftover = re.sub(r"\{\{|\}\}|\{\d+\}", "", template)
        if "{" in leftover or "}" in leftover:
            raise ExpressionError(f"format string has an unbalanced brace: {template!r}")
        return result


def lookup(mapping, key):
    """A property of a context object, ignoring case like GitHub."""
    if key in mapping:
        return mapping[key]
    for name, value in mapping.items():
        if isinstance(name, str) and isinstance(key, str) and name.casefold() == key.casefold():
            return value
    return None


STATUS_FUNCTIONS = ("success", "failure", "cancelled", "always")


def status_of(cancelled):
    return "cancelled" if cancelled else "success"


def evaluate(expression, context, cancelled=False, status=None):
    """Value of one expression (no ${{ }} around it). The status functions read `status` (success, failure, cancelled or skipped); `cancelled=True` means status cancelled."""
    return Parser(expression, context, status or status_of(cancelled)).parse()


def interpolate(text, context, cancelled=False, status=None):
    """A workflow string that may hold ${{ }} parts: the value of a lone expression, else the text with each part turned into text."""
    parts = re.split(r"\$\{\{(.*?)\}\}", text, flags=re.S)
    if len(parts) == 1:
        return text
    if len(parts) == 3 and not parts[0].strip() and not parts[2].strip():
        return evaluate(parts[1], context, cancelled, status)
    return "".join(to_text(evaluate(part, context, cancelled, status)) if index % 2 else part for index, part in enumerate(parts))


def condition(value, context, cancelled=False, status=None):
    """GitHub truthiness of an expression or `if:` value exactly as written, with no implicit success() (see runs())."""
    if isinstance(value, bool):
        return value
    return truthy(interpolate(value, context, cancelled, status) if "${{" in value else evaluate(value, context, cancelled, status))


def has_status_function(value):
    if not isinstance(value, str):
        return False
    tokens = tokenize(value.replace("${{", " ").replace("}}", " "))
    return any(kind == "name" and name in STATUS_FUNCTIONS and following == ("op", "(")
               for (kind, name), following in zip(tokens, tokens[1:] + [(None, None)]))


def runs(if_expression, context, job_status="success"):
    """Whether a job or step with this `if` (None when it has none) runs: without a status function GitHub requires success() as well."""
    if if_expression is None:
        return job_status == "success"
    if not has_status_function(if_expression):
        return job_status == "success" and condition(if_expression, context, status=job_status)
    return condition(if_expression, context, status=job_status)


def job_runs(if_expression, context, needs_results=None):
    """Whether a job runs, given the results of the jobs it needs (taken from context['needs'] when not passed): a failed or cancelled need skips it unless its `if`
    has a status function, and a skipped need skips it the same way."""
    results = list(needs_results) if needs_results is not None else [need.get("result") for need in (lookup(context, "needs") or {}).values()]
    status = "failure" if "failure" in results else "cancelled" if "cancelled" in results else "skipped" if "skipped" in results else "success"
    return runs(if_expression, context, status)


def evaluate_if(text, event, only_if_server_exists, server_exists):
    """The `if:` of one infra.yml plan step, with the three values those conditions read."""
    return runs(text, {"github": {"event_name": event}, "inputs": {"only_if_server_exists": only_if_server_exists},
                       "steps": {"exists": {"outputs": {"server_exists": server_exists}}}})
