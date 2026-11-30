"""Sign an impression plate from the measured full-frame direction bins."""
from image_lab.validation import timestamp

# The two fixed shop plates. Main texture first, auxiliary texture second.
PLATES = (
    {"plate": "A", "main": 35, "auxiliary": 50},
    {"plate": "B", "main": 110, "auxiliary": 150},
)
BIN_TOLERANCE = 10
LIMIT = 0.10
FIRST_ARTICLE_TOLERANCE = 5


def axis_distance(first, second):
    """Shortest distance between two directions with 180-degree repetition."""
    return abs(((first - second + 90) % 180) - 90)


def candidate(report, plate):
    main, auxiliary = plate["main"], plate["auxiliary"]
    # Each bin is visited once; the `or` only decides inclusion, so a bin that
    # falls under both axis ranges still counts one time.
    double = sum(
        row["count"] for row in report["histogram"]
        if axis_distance(row["direction"], main) <= BIN_TOLERANCE
        or axis_distance(row["direction"], auxiliary) <= BIN_TOLERANCE
    )
    qualified = report["qualified"]
    return {
        "plate": plate["plate"],
        "main": main,
        "auxiliary": auxiliary,
        "angle": axis_distance(main, auxiliary),
        "verification": {"axis": main, "only": "main"},
        "double_points": int(double),
        "qualified": int(qualified),
        "ratio": double / qualified if qualified else None,
        "within_limit": bool(qualified) and double * 10 <= qualified,
    }


def dominates(challenger, incumbent):
    """No worse on either count, and better on at least one."""
    no_worse = challenger["double_points"] <= incumbent["double_points"] and challenger["angle"] >= incumbent["angle"]
    better = challenger["double_points"] < incumbent["double_points"] or challenger["angle"] > incumbent["angle"]
    return no_worse and better


def evaluate(report):
    candidates = [candidate(report, plate) for plate in PLATES]
    usable = [row for row in candidates if row["within_limit"]]
    # Plate A stands by default. The other plate is signed only when it is no
    # worse on both double-struck points and intersection angle, and better on
    # at least one. If both are over the limit, no order is opened.
    chosen = usable[0] if usable else None
    for row in usable[1:]:
        if chosen is not None and dominates(row, chosen):
            chosen = row
    for row in candidates:
        row["selected"] = bool(chosen and row["plate"] == chosen["plate"])
    reason = None
    if not candidates[0]["qualified"]:
        reason = "no_evidence"
    elif not usable:
        reason = "both_over_limit"
    return {
        "qualified": int(report["qualified"]),
        "limit": LIMIT,
        "bin_tolerance": BIN_TOLERANCE,
        "first_article_tolerance": FIRST_ARTICLE_TOLERANCE,
        "candidates": candidates,
        "selection": chosen["plate"] if chosen else None,
        "blocked": chosen is None,
        "reason": reason,
    }


def sign(evaluation, source_revision):
    chosen = next(row for row in evaluation["candidates"] if row["selected"])
    return {
        "plate": chosen["plate"],
        "main": chosen["main"],
        "auxiliary": chosen["auxiliary"],
        "angle": chosen["angle"],
        "double_points": chosen["double_points"],
        "qualified": chosen["qualified"],
        "ratio": chosen["ratio"],
        "limit": LIMIT,
        "verification": chosen["verification"],
        "evaluation": evaluation,
        "source_revision": source_revision,
        "signed_at": timestamp(),
        "first_article": None,
        "attempts": [],
    }


def label(evaluation):
    if evaluation["reason"] == "no_evidence":
        return "全框没有方向证据，两副版都不能开单"
    if evaluation["reason"] == "both_over_limit":
        return "两副版都超过10%重纹上限，不开单"
    return ""
