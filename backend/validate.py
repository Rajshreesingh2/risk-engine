"""Request validation. Every number from the browser is range-checked here, and again by the C++ programs."""
from __future__ import annotations

import math


class ValidationError(ValueError):
    pass


def number(obj: dict, key: str, lo: float, hi: float, integer: bool = False):
    v = obj[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValidationError(f"{key} must be a number")
    if integer and v != int(v):
        raise ValidationError(f"{key} must be a whole number")
    if not lo <= v <= hi:
        raise ValidationError(f"{key} must be between {lo:g} and {hi:g}")
    return int(v) if integer else float(v)


# name: (low, high, integer, default)
ENGINE_FIELDS = {
    "paths": (1000, 2_000_000, True, 20000),
    "threads": (1, 64, True, 1),
    "buckets": (1, 100, True, 10),
    "memory_mb": (16, 65536, True, 2048),
    "max_move_pct": (0.01, 50.0, False, 0.5),
    "max_age_ms": (10, 3_600_000, True, 2000),
}
SIM_FIELDS = {
    "vol": (0.01, 2.0, False, 0.2),
    "rf": (-0.5, 0.5, False, 0.06),
    "tick_move": (0.0, 0.01, False, 0.0002),
    "rate": (1, 20000, True, 1000),
    "drop": (0.0, 1.0, False, 0.0),
    "dup": (0.0, 1.0, False, 0.0),
    "reorder": (0.0, 1.0, False, 0.0),
    "burst": (1, 1000, True, 1),
}
DEFAULT_BOOK = [{"strike": 40.0, "quantity": 1.0}]


def default_config() -> dict:
    return {
        "engine": {k: d for k, (_, _, _, d) in ENGINE_FIELDS.items()} | {"book": [dict(p) for p in DEFAULT_BOOK]},
        "sim": {k: d for k, (_, _, _, d) in SIM_FIELDS.items()},
    }


def _fields(section: dict, table: dict, name: str) -> dict:
    if not isinstance(section, dict):
        raise ValidationError(f"{name} must be an object")
    out = {}
    for k, v in section.items():
        if k == "book" and table is ENGINE_FIELDS:
            continue
        if k not in table:
            raise ValidationError(f"unknown {name} setting '{k}'")
        lo, hi, integer, _ = table[k]
        out[k] = number(section, k, lo, hi, integer)
    return out


def book(value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 50:
        raise ValidationError("book must list 1 to 50 positions")
    out = []
    for i, p in enumerate(value):
        if not isinstance(p, dict) or set(p) != {"strike", "quantity"}:
            raise ValidationError(f"position {i + 1} needs exactly strike and quantity")
        strike = number(p, "strike", 0.01, 1e6)
        qty = number(p, "quantity", -1e6, 1e6)
        if qty == 0:
            raise ValidationError(f"position {i + 1}: quantity must not be zero")
        out.append({"strike": strike, "quantity": qty})
    return out


def merge_config(current: dict, patch: dict) -> tuple[dict, bool, dict]:
    """Returns (new full config, engine restart needed, sim changes). Raises ValidationError."""
    if not isinstance(patch, dict) or not set(patch) <= {"engine", "sim"}:
        raise ValidationError("body must be an object with 'engine' and/or 'sim'")
    new = {"engine": dict(current["engine"]), "sim": dict(current["sim"])}
    sim_changes: dict = {}
    if "engine" in patch:
        eng = _fields(patch["engine"], ENGINE_FIELDS, "engine")
        if "book" in patch["engine"]:
            eng["book"] = book(patch["engine"]["book"])
        new["engine"].update(eng)
    if "sim" in patch:
        sim_changes = _fields(patch["sim"], SIM_FIELDS, "sim")
        new["sim"].update(sim_changes)
    return new, new["engine"] != current["engine"], sim_changes


def book_text(positions: list[dict]) -> str:
    return ",".join(f"{p['strike']!r}:{p['quantity']!r}" for p in positions)


# Pricing-job parameters: name -> (low, high, integer). The C++ program range-checks again.
PRICE_FIELDS = {
    "spot": (0.01, 1e6, False), "vol": (0.01, 2.0, False), "rate": (-0.5, 0.5, False),
    "strike": (0.01, 1e6, False), "maturity": (0.05, 30.0, False), "dates": (1, 400, True),
    "train_paths": (1000, 10_000_000, True), "price_paths": (1000, 10_000_000, True),
    "buckets": (1, 100, True), "threads": (1, 64, True), "seed": (0, 9e15, True),
    "bump": (0.001, 0.5, False), "tree_steps": (100, 20000, True), "memory_mb": (16, 65536, True),
}
SENS_FIELDS = {
    "spot": (0.01, 1e6, False), "vol": (0.01, 2.0, False), "rate": (-0.5, 0.5, False),
    "strike": (0.01, 1e6, False), "maturity": (0.05, 30.0, False), "dates": (1, 400, True),
    "points": (5, 101, True), "span": (0.02, 0.5, False), "tree_steps": (100, 5000, True),
}


def job_params(body, table: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("body must be an object")
    out = {}
    for k in body:
        if k not in table:
            raise ValidationError(f"unknown parameter '{k}'")
        lo, hi, integer = table[k]
        out[k] = number(body, k, lo, hi, integer)
    return out

SCEN_FIELDS = {"tree_steps": (100, 3000, True)}
