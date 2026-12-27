"""Pure forecast math. Values are scalars or [low, expected, high] assumptions."""

import json
import math
from pathlib import Path

HERE = Path(__file__).parent
CATALOG = json.loads((HERE / "catalog.json").read_text(encoding="utf8"))
SCENARIOS = ("low", "expected", "high")
TRAFFIC = {"customers": 1, "users": 100, "active_pct": 30, "sessions": 2, "days": 30}
BASES = ("month", "day", "customer", "user", "active_day", "session")
FIELDS = {
    "calls": 1,
    "units": 1,
    "input": 0,
    "output": 0,
    "image": 0,
    "cached_pct": 0,
    "write_pct": 0,
    "batch": 1,
    "quantity": 1,
}
PRICE_KEYS = {"input", "output", "cached", "write", "image", "rate", "unit", "source"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def string(value, path):
    require(isinstance(value, str) and value.strip(), path + " needs text")


def keys(obj, allowed, path):
    require(isinstance(obj, dict), path + " must be an object")
    extra = set(obj) - set(allowed)
    require(not extra, path + " has unknown fields " + ", ".join(sorted(extra)))


def number(v, name, scalar=False):
    if isinstance(v, list) and not scalar:
        require(len(v) == 3, name + " needs [low, expected, high]")
        for x in v:
            number(x, name, True)
        return
    limit = 100 if name.endswith("_pct") else 31 if name == "days" else 1e12
    minimum = 1 if name in ("batch", "days") else 0
    require(
        type(v) in (int, float) and minimum <= v <= limit,
        f"{name} must be between {minimum} and {limit}",
    )
    if name in ("days", "batch"):
        require(v == int(v), name + " must be a whole number")


def pick(value, scenario):
    return value[scenario] if isinstance(value, list) else value


def price(item):
    return item.get("price") or CATALOG["models"].get(item["model"])


def alternative(item):
    if not item.get("suggestion"):
        return None
    change = item["suggestion"]["change"]
    original = {k: v for k, v in item.items() if k != "suggestion"}
    if "model" in change and change["model"] != item["model"]:
        original.pop("price", None)
    return {**original, **change}


def validate_item(item, path, candidate=False):
    allowed = set(FIELDS) | {"model", "price", "kind", "note"}
    keys(item, allowed if candidate else allowed | {"suggestion"}, path)
    string(item.get("model"), path + ".model")
    if "note" in item:
        string(item["note"], path + ".note")
    require(
        item.get("kind", "inference") in ("inference", "infrastructure"),
        path + " has invalid kind",
    )
    for k in FIELDS.keys() & item.keys():
        number(item[k], k)
    for s in range(3):
        require(
            sum(pick(item.get(k, 0), s) for k in ("cached_pct", "write_pct")) <= 100,
            path + " cache reads and writes together cannot exceed 100%",
        )
    if "price" in item:
        p = item["price"]
        keys(p, PRICE_KEYS, path + ".price")
        for k in p.keys() - {"unit", "source"}:
            number(p[k], "price." + k, True)
        if "source" in p:
            string(p["source"], path + ".price.source")
        if "rate" in p:
            keys(p, {"rate", "unit", "source"}, path + ".price")
            string(p.get("unit"), path + ".price.unit")
        else:
            require(
                "input" in p and "output" in p and "unit" not in p,
                path + " needs input and output per million or rate and unit",
            )
    p = price(item)
    token_fields = {"input", "output", "image", "cached_pct", "write_pct"}
    if p and "rate" in p:
        require(
            not token_fields.intersection(item),
            path + " is billed per " + p["unit"] + ", use units",
        )
    elif p or token_fields.intersection(item):
        require(
            "units" not in item and bool({"input", "output", "image"}.intersection(item)),
            path + " needs token counts per call",
        )
        if p:
            for k, rate in (("write_pct", "write"), ("cached_pct", "cached")):
                require(
                    rate in p or all(pick(item.get(k, 0), s) == 0 for s in range(3)),
                    path + " needs an explicit " + rate + " rate",
                )
    if "suggestion" in item:
        sug = item["suggestion"]
        keys(sug, {"title", "tradeoff", "effort", "change"}, path + ".suggestion")
        for k in ("title", "tradeoff", "effort"):
            string(sug.get(k), path + ".suggestion." + k)
        keys(
            sug.get("change"),
            set(FIELDS) | {"model", "price"},
            path + ".suggestion.change",
        )
        validate_item(alternative(item), path + ".alternative", True)


def validate(plan):
    keys(plan, {"project", "scope", "traffic", "features"}, "plan")
    for key in ("project", "scope"):
        string(plan.get(key), key)
    keys(plan.get("traffic"), TRAFFIC, "traffic")
    for k, v in plan["traffic"].items():
        number(v, k)
    require(
        isinstance(plan.get("features"), list) and plan["features"],
        "Add at least one feature",
    )
    for i, f in enumerate(plan["features"]):
        path = f"features[{i}]"
        keys(
            f,
            {"name", "basis", "frequency", "adoption_pct", "evidence", "note", "items"},
            path,
        )
        for k in ("name", "evidence", "note"):
            string(f.get(k), path + "." + k)
        require(f.get("basis") in BASES, path + ".basis must be one of " + ", ".join(BASES))
        number(f.get("frequency", 1), "frequency")
        number(f.get("adoption_pct", 100), "adoption_pct")
        require(
            isinstance(f.get("items"), list) and f["items"],
            path + " needs billable items",
        )
        for j, item in enumerate(f["items"]):
            validate_item(item, f"{path}.items[{j}]")
    return plan


def item_cost(item, events, scenario):
    p = price(item)
    a = {k: pick(item.get(k, v), scenario) for k, v in FIELDS.items()}
    batches = math.ceil(a["quantity"] / a["batch"]) if "batch" in item else a["quantity"]
    calls = events * a["calls"] * batches
    if not p:
        return calls, None
    if "rate" in p:
        return calls, calls * a["units"] * p["rate"]
    if a["input"] + a["image"] > p.get("above", math.inf):
        p = p["long"]
    read = a["cached_pct"] / 100
    write = a["write_pct"] / 100
    weighted = (
        (1 - read - write) * p["input"] + read * p.get("cached", 0) + write * p.get("write", 0)
    )
    return calls, calls * (
        a["input"] * weighted + a["image"] * p.get("image", p["input"]) + a["output"] * p["output"]
    ) / 1_000_000


def forecast(plan, scenario="expected"):
    validate(plan)
    s = SCENARIOS.index(scenario)
    t = {k: pick(plan["traffic"].get(k, v), s) for k, v in TRAFFIC.items()}
    users = t["customers"] * t["users"]
    active_days = users * t["active_pct"] / 100 * t["days"]
    bases = dict(
        month=1,
        day=t["days"],
        customer=t["customers"],
        user=users,
        active_day=active_days,
        session=active_days * t["sessions"],
    )
    features, unpriced, savings = [], [], []
    totals = dict(inference=0, infrastructure=0)
    for f in plan["features"]:
        events = (
            bases[f["basis"]]
            * pick(f.get("frequency", 1), s)
            * pick(f.get("adoption_pct", 100), s)
            / 100
        )
        rows = []
        for item in f["items"]:
            calls, cost = item_cost(item, events, s)
            kind = item.get("kind", "inference")
            if cost is None:
                unpriced.append({"feature": f["name"], "model": item["model"]})
            else:
                totals[kind] += cost
            rows.append(dict(model=item["model"], calls=calls, usd=cost, kind=kind))
            alt = alternative(item)
            if alt and cost is not None:
                new = item_cost(alt, events, s)[1]
                if new is not None and new < cost:
                    savings.append(
                        dict(
                            feature=f["name"],
                            model=item["model"],
                            usd=cost - new,
                            **item["suggestion"],
                        )
                    )
        features.append(
            dict(
                name=f["name"],
                events=events,
                items=rows,
                usd=sum(r["usd"] or 0 for r in rows),
            )
        )
    total = sum(totals.values())
    return dict(
        scenario=scenario,
        monthly_usd=total,
        annual_usd=total * 12,
        per_customer_usd=total / t["customers"] if t["customers"] else None,
        per_user_usd=total / users if users else None,
        categories=totals,
        features=features,
        unpriced=unpriced,
        partial=bool(unpriced),
        savings=sorted(savings, key=lambda x: -x["usd"]),
    )


def report(plan):
    validate(plan)
    data = json.dumps(
        dict(plan=plan, catalog=CATALOG, traffic=TRAFFIC, fields=FIELDS),
        ensure_ascii=True,
        allow_nan=False,
    ).replace("<", "\\u003c")
    return (HERE / "report.html").read_text(encoding="utf8").replace("__DATA__", data)
