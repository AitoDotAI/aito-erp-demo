"""`$why` propositions that are not plain statements: `$not`, `$on`, `$or`.

An absent word drawn as a chip would read as a present one, so these are
read out as a sentence.
"""

from src.matching_service import _reasons
from src.why_processor import _proposition_to_string, process_factors
from src.matching_service import _reasons
from src.why_processor import _proposition_to_string, process_factors
from src.why_reading import is_plain, read


def _not(word):
    return {"$not": {"text": {"$match": word}}}


def _match(word):
    return {"text": {"$match": word}}


TWO_ABSENT_ONE_HELD = {"$on": [{"$and": [_not("reset"), _not("link")]}, _match("password")]}
THREE_ABSENT_TWO_HELD = {"$on": [{"$and": [_not("w4"), _not("w1"), _not("w2")]},
                                 {"$or": [_match("w0"), _match("w3")]}]}


def test_absent_words_although_one_word_is_held():
    assert read(TWO_ABSENT_ONE_HELD) == (
        "text contains neither reset nor link, although it contains password")


def test_several_held_words():
    assert read(THREE_ABSENT_TWO_HELD) == (
        "text contains none of w4, w1 or w2, although it contains w0 or w3")


def test_not_alone():
    assert read(_not("reset")) == "text does not contain reset"
    assert read({"text": {"$not": {"$match": "reset"}}}) == "text does not contain reset"


def test_unknown_operator_is_shown_as_text():
    prop = {"$near": {"text": "reset"}}
    assert read(prop) == '{"$near": {"text": "reset"}}'
    assert read({"$not": prop}) == 'not ({"$near": {"text": "reset"}})'
    assert read({"text": {"$fuzzy": "reset"}}) == '{"text": {"$fuzzy": "reset"}}'


def test_not_both_is_not_neither():
    assert read({"$not": {"$and": [_match("a"), _match("b")]}}) == "not (text contains a and b)"


def test_only_statements_that_hold_as_written_are_plain():
    assert is_plain(_match("password"))
    assert is_plain({"$and": [_match("a"), {"vendor": "X"}]})
    for prop in (_not("reset"), TWO_ABSENT_ONE_HELD, {"$or": [_match("a"), _match("b")]},
                 {"text": {"$not": {"$match": "a"}}}, {"$and": [_match("a"), _not("b")]}):
        assert not is_plain(prop), prop


def test_the_tooltip_string_is_the_sentence():
    assert _proposition_to_string(TWO_ABSENT_ONE_HELD) == (
        "text contains neither reset nor link, although it contains password")


def test_an_absent_word_is_never_a_word_chip():
    hit = {"$p": 0.5, "$why": {"type": "product", "factors": [
        {"type": "relatedPropositionLift", "value": 3.0, "proposition": TWO_ABSENT_ONE_HELD,
         "highlight": [{"field": "text", "highlight": "«reset» «password»"}]},
        {"type": "relatedPropositionLift", "value": 2.0, "proposition": _not("link")}]}}
    assert [r["text"] for r in _reasons(hit, {})] == [
        "text contains neither reset nor link, although it contains password",
        "text does not contain link"]


def test_not_over_two_comparisons_is_not_both():
    prop = {"$not": {"amount": {"$gte": 10, "$lt": 50}}}
    assert read(prop) == "not (amount ≥ 10 and amount < 50)"


def test_not_over_two_fields_is_not_both():
    prop = {"$not": {"text": {"$match": "a"}, "vendor": "X"}}
    assert read(prop) == "not (text contains a and vendor is X)"


def test_it_replaces_only_a_leading_field_name():
    prop = {"$on": [{"$not": {"amount": 5}}, {"$not": {"amount": {"$gt": 3}}}]}
    assert read(prop) == "amount is not 5, although not (amount > 3)"


def test_nested_or():
    prop = {"$or": [{"$or": [_match("a"), _match("b")]}, _match("c")]}
    assert read(prop) == "text contains a, b or c"


def test_numeric_and_starts_with_are_known():
    assert is_plain({"quantity": {"$numeric": 6}})
    assert read({"quantity": {"$numeric": 6}}) == "quantity is 6"
    assert read({"$not": {"name": {"$startsWith": "Ko"}}}) == "name does not start with Ko"


def test_a_numeric_factor_keeps_its_chip_and_highlight():
    prop = {"$and": [{"description": {"$match": "tote"}}, {"quantity": {"$numeric": 6}}]}
    why = {"type": "product", "factors": [
        {"type": "relatedPropositionLift", "value": 3.0, "proposition": prop,
         "highlight": [{"field": "$context.description", "highlight": "«tote»"}]},
        {"type": "relatedPropositionLift", "value": 2.0, "proposition": {"quantity": {"$numeric": 6}}}]}
    assert [r["text"] for r in _reasons({"$p": 0.5, "$why": why}, {})] == ['"tote" · quantity 6', "quantity 6"]
    assert process_factors(why, 0.5)["lifts"][0]["highlights"]
