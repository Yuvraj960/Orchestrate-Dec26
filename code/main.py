"""Main CLI entry point generating output.csv from marketing_requests.csv."""

from __future__ import annotations

import argparse
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config  # noqa: E402
from agent import _load_media_index, run_case  # noqa: E402
from csv_writer import write_output_csv  # noqa: E402
from data_loader import DatasetRepository, load_requests_csv  # noqa: E402
from llm_client import set_run_id  # noqa: E402
from media_preprocessor import build_media_index  # noqa: E402
from schemas import CaseOutputRecord  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the HackerRank Orchestrate marketing allocation agent.")
    parser.add_argument("--dataset", type=Path, default=config.DATASET_DIR, help="Path to dataset directory")
    parser.add_argument("--input", type=Path, default=None, help="Input requests CSV path")
    parser.add_argument("--output", type=Path, default=config.DEFAULT_OUTPUT_CSV, help="Output CSV path")
    parser.add_argument("--limit", type=int, default=None, help="Optional limit on number of requests")
    parser.add_argument("--workers", type=int, default=config.DEFAULT_WORKERS, help="Worker thread count")
    parser.add_argument("--reset-ledger", action="store_true", help="Reset usage_ledger.jsonl before run")
    parser.add_argument("--skip-media-build", action="store_true", help="Skip building media_index.json if missing")
    args = parser.parse_args()

    input_csv = args.input or (args.dataset / "marketing_requests.csv")
    if args.reset_ledger and config.USAGE_LEDGER_PATH.exists():
        config.USAGE_LEDGER_PATH.unlink()

    set_run_id(uuid.uuid4().hex[:12])

    if not args.skip_media_build and not config.MEDIA_INDEX_PATH.exists():
        print("Media cache not found; building media_index.json for 88 assets...", flush=True)
        build_media_index(force=False)

    repo = DatasetRepository(args.dataset)
    requests = load_requests_csv(input_csv)
    if args.limit is not None:
        requests = requests[: args.limit]

    media_index = _load_media_index()
    results_by_id: dict[str, CaseOutputRecord] = {}

    if args.workers <= 1:
        for idx, req in enumerate(requests, 1):
            rec, trace = run_case(repo, req, media_index=media_index)
            results_by_id[req.case_id] = rec
            if trace.verifier_errors:
                print(f"[WARN] {req.case_id} verifier errors: {trace.verifier_errors}", flush=True)
            if idx % 25 == 0 or idx == len(requests):
                print(f"Processed {idx}/{len(requests)} cases", flush=True)
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(run_case, repo, req, media_index): req.case_id for req in requests}
            done_cnt = 0
            for fut in as_completed(futs):
                cid = futs[fut]
                rec, trace = fut.result()
                results_by_id[cid] = rec
                done_cnt += 1
                if trace.verifier_errors:
                    print(f"[WARN] {cid} verifier errors: {trace.verifier_errors}", flush=True)
                if done_cnt % 25 == 0 or done_cnt == len(requests):
                    print(f"Processed {done_cnt}/{len(requests)} cases", flush=True)

    ordered = [results_by_id[r.case_id] for r in requests]
    write_output_csv(ordered, args.output)
    print(f"Wrote {len(ordered)} rows to {args.output}", flush=True)


if __name__ == "__main__":
    main()
