"""Exact numeric parsing and contest scoring, with no binary float arithmetic."""

import re
from decimal import Decimal, InvalidOperation
from functools import lru_cache

NUMBER = re.compile(r"^\+?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?[kmbt]?$", re.I | re.ASCII)


def parse_number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("Use a positive number, such as 300, 5k, 1.5m, 3b, 3.5t or 3e9.")
    text = str(value).strip()
    return _parse_text(text)


@lru_cache(maxsize=8192)
def _parse_text(text):
    if not text or len(text) > 100 or not NUMBER.fullmatch(text):
        raise ValueError("Use a positive number, such as 300, 5k, 1.5m, 3b, 3.5t or 3e9.")
    multiplier = {"k": 3, "m": 6, "b": 9, "t": 12}.get(text[-1:].lower(), 0)
    if multiplier:
        text = text[:-1]
    try:
        number = Decimal(text.replace(",", ""))
        # Construct a new exponent instead of multiplying in a limited precision context.
        sign, digits, exponent = number.as_tuple()
        number = Decimal((sign, digits, exponent + multiplier))
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError("That number is not valid.") from None
    if not number.is_finite() or number < Decimal("1e-100") or number > Decimal("1e100"):
        raise ValueError("Numbers must be positive and between 1e-100 and 1e100.")
    return number


def numeric_text(value):
    number = parse_number(value)
    text = format(number, "f")
    text = text.rstrip("0").rstrip(".") if "." in text else text
    if len(text) > 100:
        sign, digits, exponent = number.as_tuple()
        digits = list(digits)
        while len(digits) > 1 and digits[-1] == 0:
            digits.pop()
            exponent += 1
        return format(Decimal((sign, tuple(digits), exponent)), "E")
    return text


@lru_cache(maxsize=16384, typed=True)
def interval(low, high, answer, ratio_rule="floor"):
    lo, hi, truth = parse_number(low), parse_number(high), parse_number(answer)
    if lo > hi:
        raise ValueError("The minimum must be less than or equal to the maximum.")
    ln, ld = lo.as_integer_ratio()
    hn, hd = hi.as_integer_ratio()
    numerator, denominator = hn * ld, hd * ln
    if ratio_rule == "floor":
        ratio = numerator // denominator
    elif ratio_rule == "ceil_minus_one":
        ratio = (numerator + denominator - 1) // denominator - 1
    else:
        raise ValueError("Choose floor or ceil_minus_one for the interval ratio rule.")
    return lo <= truth <= hi, ratio


def standings(teams, questions, slips, settings):
    answers = {q["number"]: q["answer"] for q in questions}
    latest = {}
    counts = {}
    for slip in slips:
        key = (slip["team_id"], slip["question"])
        counts[slip["team_id"]] = counts.get(slip["team_id"], 0) + 1
        if key not in latest or slip["slip_number"] > latest[key]["slip_number"]:
            latest[key] = slip
    results = []
    for team in teams:
        good_count, total = 0, int(settings["base_score"])
        question_results = []
        for question in range(1, settings["question_count"] + 1):
            slip = latest.get((team["id"], question))
            if slip:
                good, ratio = (False, 0) if slip.get("invalid_reason") else interval(slip["low"], slip["high"], answers[question], settings.get("ratio_rule", "floor"))
                if good:
                    good_count += 1
                    total += ratio
                question_results.append({"question": question, "status": "good" if good else "miss", "ratio": str(ratio) if good else None})
            else:
                question_results.append({"question": question, "status": "blank", "ratio": None})
        score = total * int(settings["miss_multiplier"]) ** (int(settings["question_count"]) - good_count)
        results.append({"team_id": team["id"], "team_name": team["name"], "good_count": good_count,
                        "slips_used": counts.get(team["id"], 0), "score": str(score), "question_results": question_results})
    results.sort(key=lambda row: (int(row["score"]), row["team_id"]))
    previous = None
    rank = 0
    for position, row in enumerate(results, 1):
        if row["score"] != previous:
            rank = position
        row["rank"] = rank
        previous = row["score"]
    return results, latest
