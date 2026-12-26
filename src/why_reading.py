"""Read a `$why` proposition as a sentence.

Most propositions are plain ("vendor is Kesko") and the UI draws them as
field/value chips. Some are not: `$not` says something is absent, `$on`
says "A, given B", `$or` says one of several. Drawn as chips they would
claim the opposite, or too much, so they are read out as one sentence:

    text contains neither reset nor link, although it contains password

An operator this module does not know is shown as the text of the
proposition. Nothing is dropped and nothing raises.
"""

import json
from typing import Any, Callable

# operator -> (verb, negated verb, verb before "neither" / "none of")
_VERBS = {
    "$has": ("has", "does not have", "has"),
    "$is": ("is", "is not", "is"),
    "$match": ("contains", "does not contain", "contains"),
    "$numeric": ("is", "is not", "is"),
    "$startsWith": ("starts with", "does not start with", "starts with"),
}
_COMPARISONS = {"$gt": ">", "$lt": "<", "$gte": "≥", "$lte": "≤"}
_GROUPS = ("$and", "$group")

Skip = Callable[[str], bool]


def _keep(_field: str) -> bool:
    return False


def is_plain(prop: Any) -> bool:
    """True when every part of `prop` is a statement that holds as written."""
    if not isinstance(prop, dict):
        return True
    for key, value in prop.items():
        if key in _GROUPS and isinstance(value, list):
            if not all(is_plain(part) for part in value):
                return False
        elif key.startswith("$"):
            return False
        elif isinstance(value, dict):
            if not all(op in _VERBS or op in _COMPARISONS for op in value):
                return False
    return True


def fields_of(prop: Any) -> list[str]:
    """The field names `prop` mentions, in order, each once."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key.startswith("$"):
                    walk(value)
                elif key not in found:
                    found.append(key)

    walk(prop)
    return found


def read(prop: Any, skip: Skip = _keep) -> str:
    """`prop` as a sentence; "" when `skip` leaves nothing of it."""
    return _say(_parts(prop, False, skip))


# A part is (field, operator, value, negated, any_of), or (None, None, text,
# False, False) for text that is already a sentence.

def _text(text: str) -> tuple:
    return (None, None, text, False, False)


def _raw(node: Any, negated: bool) -> list[tuple]:
    text = node if isinstance(node, str) else json.dumps(node, ensure_ascii=False, default=str)
    return [_text(f"not ({text})" if negated else text)]


def _parts(node: Any, negated: bool, skip: Skip) -> list[tuple]:
    if node is None:
        return []
    if not isinstance(node, dict):
        return _raw(node, negated)
    if negated and len(node) > 1:
        return _not_all(_parts(node, False, skip))
    out: list[tuple] = []
    for key, value in node.items():
        if key == "$not":
            out += _parts(value, not negated, skip)
        elif key in _GROUPS and isinstance(value, list):
            inner = [part for item in value for part in _parts(item, False, skip)]
            if not negated:
                out += inner
            elif len(inner) == 1:
                out += [part for item in value for part in _parts(item, True, skip)]
            elif inner:
                out += _not_all(inner)
        elif key == "$or" and isinstance(value, list):
            if negated:
                out += [part for item in value for part in _parts(item, True, skip)]
            else:
                out += _any_of([_parts(item, False, skip) for item in value])
        elif key == "$on" and isinstance(value, list) and len(value) == 2:
            said = _given(_parts(value[0], False, skip), _parts(value[1], False, skip))
            if said:
                out.append(_text(f"not ({said})" if negated else said))
        elif key.startswith("$"):
            out += _raw({key: value}, negated)
        elif not skip(key):
            out += _clause(key, value, negated)
    return out


def _not_all(parts: list[tuple]) -> list[tuple]:
    """The negation of several parts holding together: "not both", which is not "neither"."""
    if not parts:
        return []
    if len(parts) == 1 and parts[0][0] is not None and not parts[0][4]:
        field, op, value, negated, _ = parts[0]
        return [(field, op, value, not negated, False)]
    return [_text(f"not ({_say(parts)})")]


def _clause(field: str, condition: Any, negated: bool) -> list[tuple]:
    if not isinstance(condition, dict):
        return [(field, "$is", condition, negated, False)]
    if negated and len(condition) > 1:
        return _not_all(_clause(field, condition, False))
    out: list[tuple] = []
    for op, value in condition.items():
        if op == "$not":
            out += _clause(field, value, not negated)
        elif (op in _VERBS or op in _COMPARISONS) and not isinstance(value, (dict, list)):
            out.append((field, op, value, negated, False))
        else:
            out += _raw({field: {op: value}}, negated)
    return out


def _any_of(choices: list[list[tuple]]) -> list[tuple]:
    choices = [choice for choice in choices if choice]
    if len(choices) < 2:
        return [part for choice in choices for part in choice]
    singles = [choice[0] for choice in choices if len(choice) == 1]
    same = {(part[0], part[1], part[3]) for part in singles}
    if len(singles) == len(choices) and len(same) == 1:
        field, op, _value, negated, _ = singles[0]
        if field is not None and op in _VERBS and not negated:
            # a nested "or" on the same field joins the same list
            values = tuple(v for part in singles for v in (part[2] if part[4] else (part[2],)))
            return [(field, op, values, False, True)]
    return [_text(" or ".join(_say(choice) for choice in choices))]


def _given(first: list[tuple], second: list[tuple]) -> str:
    if not first or not second:
        return _say(first)
    absent = all(part[3] for part in first)
    said = _say(second)
    fields = {part[0] for part in first + second}
    if absent and len(fields) == 1 and None not in fields:
        label = _label(next(iter(fields))) + " "
        if said.startswith(label):
            said = "it " + said[len(label):]
    return f"{_say(first)}{', although ' if absent else ', given that '}{said}"


def _label(field: str) -> str:
    return field


def _listed(values: list, last: str) -> str:
    words = [str(v) for v in values]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}"


def _say(parts: list[tuple]) -> str:
    groups: list[tuple[tuple, list]] = []
    for field, op, value, negated, any_of in parts:
        key = (field, op, negated, any_of)
        if field is None:
            groups.append((key, [value]))
        elif groups and groups[-1][0] == key and not any_of:
            groups[-1][1].append(value)
        else:
            groups.append((key, list(value) if any_of else [value]))
    return " and ".join(_say_group(key, values) for key, values in groups)


def _say_group(key: tuple, values: list) -> str:
    field, op, negated, any_of = key
    if field is None:
        return str(values[0])
    name = _label(field)
    if op in _COMPARISONS:
        said = " and ".join(f"{name} {_COMPARISONS[op]} {v}" for v in values)
        return f"not ({said})" if negated else said
    verb, not_verb, before = _VERBS[op]
    if not negated:
        return f"{name} {verb} {_listed(values, 'or' if any_of else 'and')}"
    if len(values) == 1:
        return f"{name} {not_verb} {values[0]}"
    if len(values) == 2:
        return f"{name} {before} neither {values[0]} nor {values[1]}"
    return f"{name} {before} none of {_listed(values, 'or')}"
