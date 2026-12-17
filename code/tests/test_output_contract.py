"""Output CSV contract tests (header, 500 case coverage, UTF-8/LF, compact JSON)."""

import csv
import json
import pytest

import config
from csv_writer import OUTPUT_COLUMNS
from data_loader import load_requests_csv


def test_output_csv_contract_if_generated():
    if not config.DEFAULT_OUTPUT_CSV.exists():
        pytest.skip("output.csv not yet generated")

    raw = config.DEFAULT_OUTPUT_CSV.read_bytes()
    assert b"\r\n" not in raw, "output.csv must use LF (\\n) line endings, not CRLF"
    text = raw.decode("utf-8")
    assert not text.startswith("\ufeff"), "output.csv must not have UTF-8 BOM"

    expected_ids = [r.case_id for r in load_requests_csv(config.DEFAULT_INPUT_CSV)]
    with config.DEFAULT_OUTPUT_CSV.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        assert header == OUTPUT_COLUMNS
        rows = list(reader)

    assert len(rows) == len(expected_ids) == 500
    assert [r[0] for r in rows] == expected_ids

    json_cols = [1, 3, 4, 5, 6]
    for r in rows:
        for idx in json_cols:
            cell = r[idx]
            assert "\n" not in cell and "\r" not in cell
            parsed = json.loads(cell)
            assert isinstance(parsed, list)
        float(r[2])
        assert r[7].strip() != ""
