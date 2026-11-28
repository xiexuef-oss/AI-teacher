"""Offline metadata coverage check; never reads questions or calls a provider."""

import argparse
import csv
import json
from collections import defaultdict
from hashlib import file_digest
from pathlib import Path

from summarize_evaluation import read_results
from validate_evaluation_manifest import required_stratum, validate_manifest


def _sha256(path):
    with Path(path).open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def check_coverage(manifest, results, *, minimum=300, required_groups=(), required_strata=()):
    failure = {"ready": False, "groups": []}
    try:
        manifest_sha256 = _sha256(manifest)
        registration = validate_manifest(manifest, minimum=minimum, required_strata=required_strata)
        strata = {"strata": registration["strata"]} if "strata" in registration else {}
        if not registration["ready"]:
            if strata and _sha256(manifest) != manifest_sha256:
                return {**failure, "code": "metadata_changed_during_check"}
            return {**failure, **strata, "code": "incomplete_registration"}
        results_sha256 = _sha256(results)
        rows, errors = read_results(results)
        if errors:
            return {**failure, "code": "invalid_results"}
        with Path(manifest).open(encoding="utf-8-sig", newline="") as source:
            expected = {
                row["item_id"].strip(): row["answer_mode"].strip() for row in csv.DictReader(source)
            }
        groups = defaultdict(set, {tuple(group): set() for group in required_groups})
        for row in rows:
            if row.provider is None or row.model is None:
                return {**failure, "code": "unidentified_model"}
            if expected.get(row.item_id) != row.answer_mode:
                return {**failure, "code": "unregistered_or_mismatched_item"}
            groups[(row.task_type, row.provider, row.model)].add(row.item_id)
        if _sha256(manifest) != manifest_sha256 or _sha256(results) != results_sha256:
            return {**failure, "code": "metadata_changed_during_check"}
    except (OSError, ValueError, csv.Error, RecursionError):
        return {**failure, "code": "unreadable_or_invalid_metadata"}
    coverage = [
        {
            "task_type": key[0],
            "provider": key[1],
            "model": key[2],
            "evaluated_items": len(items),
            "missing_items": len(expected.keys() - items),
        }
        for key, items in sorted(groups.items(), key=lambda pair: tuple(v or "" for v in pair[0]))
    ]
    return {
        "ready": bool(coverage) and all(group["missing_items"] == 0 for group in coverage),
        "registered_items": len(expected),
        "minimum": minimum,
        "manifest_sha256": manifest_sha256,
        "results_sha256": results_sha256,
        "groups": coverage,
        **strata,
        "disclaimer": "Metadata coverage only; does not verify licenses, quality or release approval.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--minimum", type=int, default=300)
    parser.add_argument("--require-stratum", type=required_stratum, action="append", default=[])
    parser.add_argument(
        "--require-group",
        nargs=3,
        action="append",
        default=[],
        metavar=("TASK", "PROVIDER", "MODEL"),
        help="Require coverage for this combination, even if no results exist; repeatable.",
    )
    args = parser.parse_args()
    if args.minimum < 1:
        parser.error("minimum must be positive")
    report = check_coverage(
        args.manifest,
        args.results,
        minimum=args.minimum,
        required_groups=args.require_group,
        required_strata=args.require_stratum,
    )
    print(json.dumps(report, ensure_ascii=True, allow_nan=False))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
