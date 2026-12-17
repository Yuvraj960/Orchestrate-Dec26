"""Calibration test verifying generated sample predictions against sample_output.csv."""

import csv
import json
import pytest

import config


def test_sample_predictions_match_gold_if_present():
    pred_path = config.CACHE_DIR / "sample_pred.csv"
    if not pred_path.exists():
        pytest.skip("sample_pred.csv not yet generated")

    with config.SAMPLE_OUTPUT_CSV.open("r", encoding="utf-8", newline="") as f:
        gold = {r["case_id"]: r for r in csv.DictReader(f)}
    with pred_path.open("r", encoding="utf-8", newline="") as f:
        pred = {r["case_id"]: r for r in csv.DictReader(f)}

    assert set(pred.keys()) == set(gold.keys())
    for cid, g in gold.items():
        p = pred[cid]
        g_allocs = sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in json.loads(g["allocations_json"]))
        p_allocs = sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in json.loads(p["allocations_json"]))
        assert p_allocs == g_allocs, f"{cid} alloc mismatch"
        assert abs(float(p["unallocated_budget_usd"]) - float(g["unallocated_budget_usd"])) < 1e-4
