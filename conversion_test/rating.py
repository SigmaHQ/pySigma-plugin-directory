"""Rating of plugins from the results of run_plugin_test.py.

Each backend/pipeline combination gets a score from 0 to 100:

* A failed combination (error, empty output or timeout) scores 0.
* Otherwise the score is the weighted sum of:
  * the coverage, i.e. the percentage of converted rules (weight 80 %), and
  * the performance (weight 20 %): the conversion duration relative to the baseline conversion
    with pySigma's test backend in the same environment. Up to the baseline duration it scores
    100, decreasing linearly to 0 at three times the baseline duration. If no baseline is
    available, the score is based on the coverage only.

The scores of all combinations of a target (backend) are averaged, and the plugin score is the
average of its targets, so targets with many pipelines don't dominate the rating. Plugins that
can't be installed score 0. The grade is derived from the score; network communication during
conversion limits the grade to D.
"""

import statistics

WEIGHT_COVERAGE = 0.8
WEIGHT_PERFORMANCE = 0.2
PERFORMANCE_FULL_RATIO = 1.0  # duration relative to baseline that still scores 100
PERFORMANCE_ZERO_RATIO = 3.0  # duration relative to baseline that scores 0
GRADES = [(90, "A"), (75, "B"), (60, "C"), (40, "D"), (0, "F")]
NETWORK_MAX_GRADE = "D"
GRADE_ORDER = "ABCDF"


def performance_ratio(duration, baseline):
    if not duration or not baseline:
        return None
    return duration / baseline


def performance_score(ratio):
    if ratio is None:
        return None
    score = 100 * (PERFORMANCE_ZERO_RATIO - ratio) / (PERFORMANCE_ZERO_RATIO - PERFORMANCE_FULL_RATIO)
    return max(0.0, min(100.0, score))


def combination_score(combo, baseline):
    if combo["status"] != "ok" or combo.get("converted_percent") is None:
        return 0.0
    performance = performance_score(performance_ratio(combo["duration"], baseline))
    if performance is None:
        return combo["converted_percent"]
    return WEIGHT_COVERAGE * combo["converted_percent"] + WEIGHT_PERFORMANCE * performance


def grade(score):
    return next(g for limit, g in GRADES if score >= limit)


def rate_plugin(result) -> dict:
    """Rate a plugin result and add per-combination scores. Returns the rating."""
    combos = result.get("combinations", [])
    if result.get("install", {}).get("status") != "ok" or not combos:
        return {"score": 0.0, "grade": "F", "capped": False, "network": False, "coverage": None,
                "working": 0, "combinations": len(combos), "performance_ratio": None, "targets": {}}

    baseline = (result.get("baseline") or {}).get("duration")
    targets = {}
    for combo in combos:
        combo["performance_ratio"] = performance_ratio(combo["duration"], baseline) if combo["status"] == "ok" else None
        combo["score"] = round(combination_score(combo, baseline), 1)
        targets.setdefault(combo["target"], []).append(combo["score"])
    target_scores = {target: round(statistics.mean(scores), 1) for target, scores in sorted(targets.items())}
    score = statistics.mean(statistics.mean(scores) for scores in targets.values())

    working = [c for c in combos if c["status"] == "ok"]
    ratios = [c["performance_ratio"] for c in working if c["performance_ratio"] is not None]
    network = any(c["network"] for c in combos)
    plugin_grade = grade(score)
    capped = network and GRADE_ORDER.index(plugin_grade) < GRADE_ORDER.index(NETWORK_MAX_GRADE)
    if capped:
        plugin_grade = NETWORK_MAX_GRADE
    return {
        "score": round(score, 1),
        "grade": plugin_grade,
        "capped": capped,
        "network": network,
        "coverage": round(statistics.mean(c["converted_percent"] for c in working), 1) if working else None,
        "working": len(working),
        "combinations": len(combos),
        "performance_ratio": round(statistics.median(ratios), 2) if ratios else None,
        "targets": target_scores,
    }
