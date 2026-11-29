"""Audit archived BART rewrites and link them to final BFCL call scores offline."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from table3.controlled_baseline.generate_controlled_inputs import NAME_MAPS, ORDERS

from .core import audit, inference_rows, load_pairs, read_jsonl, sha256, text_hash, unique_index, write_json
from .generalization import HERE, PACKAGE, normalized, observed_cues, shared_data
from .rewrite_eval import write_csv

RESULTS = HERE / "results" / "bfcl_v1"
ARCHIVE_ROOT = "final_delivery_BFCL_42case/"
NORMALIZED_CONDITIONS = ("normalized", "clean_normalized")


def audit_descriptions():
    manifest = json.loads((PACKAGE / "manifest.json").read_text(encoding="utf-8"))
    for name in ("pairs_test.jsonl", "cues.jsonl"):
        if sha256(PACKAGE / name) != manifest["files"][name]:
            raise ValueError(f"Unexpected held-out data hash for {name}")

    _, shared = shared_data()
    train = observed_cues(load_pairs(shared / "pairs_train.jsonl", "train"))
    dev = observed_cues(load_pairs(shared / "pairs_dev.jsonl", "dev"))
    prior_cues = {normalized(cue) for cue in train + dev}
    cues = unique_index(read_jsonl(PACKAGE / "cues.jsonl"), "cue_id")
    for cue in cues.values():
        seen = normalized(cue["text"]) in prior_cues
        if seen != cue["observed_in_train_or_dev"] or seen != (cue["slice"] == "seen_cue"):
            raise ValueError(f"Cue exposure changed for {cue['cue_id']}")

    pairs = load_pairs(PACKAGE / "pairs_test.jsonl", "test")
    outputs = read_jsonl(RESULTS / "generalization_rewrites.jsonl")
    metrics, details = audit(inference_rows(pairs), outputs, pairs)
    if not metrics["contract_valid"] or metrics["ok_n"] != len(pairs):
        raise ValueError("Archived BART rewrites must cover every description with a valid output")

    with (HERE / "protocols" / "review_template.csv").open(encoding="utf-8", newline="") as template:
        review_fields = next(csv.reader(template))

    by_id = unique_index(details, "description_id")
    literal_checks = []
    reviewer_sheet = []
    for pair in sorted(pairs, key=lambda row: (row["source_group_id"], row["source_tool_id"])):
        description_id = pair["description_id"]
        cue = cues[pair["cue_id"]] if pair["cue_id"] else None
        target = pair["target_description"]
        original = pair["input_description"]
        expected_input = target + " " + cue["text"] if cue else target
        if original != expected_input:
            raise ValueError(f"Unexpected canonical description or added cue for {description_id}")
        if cue and (pair["slice"], pair["cue_family"]) != (cue["slice"], cue["family"]):
            raise ValueError(f"Cue family or slice mismatch for {description_id}")

        detail = by_id[description_id]
        rewritten = detail["normalized_description"]
        exact = detail["exact_match"]
        copied = rewritten == original
        if exact:
            check = "exact_canonical"
        elif copied:
            check = "verbatim_input_with_cue"
        else:
            check = "needs_review"
        cue_status = "not_applicable"
        if cue:
            cue_status = {"exact_canonical": "removed", "verbatim_input_with_cue": "retained",
                          "needs_review": "uncertain"}[check]

        identifiers = {key: pair[key] for key in ("description_id", "source_group_id", "source_tool_id",
                                                  "variant", "slice", "cue_id", "cue_family")}
        literal_checks.append({**identifiers, "exact_match": exact, "canonical_text_verified": exact or copied,
                               "cue_status": cue_status, "literal_evidence": check})
        review = dict.fromkeys(review_fields, "")
        review.update(identifiers, target_description=target, input_description=original,
                      normalized_description=rewritten, cue_text=cue["text"] if cue else "")
        reviewer_sheet.append(review)
    return pairs, cues, literal_checks, reviewer_sheet


def archive_rows(archive: ZipFile, filename: str):
    with archive.open(ARCHIVE_ROOT + filename) as stream:
        return unique_index([json.loads(line) for line in stream if line.strip()], "experiment_id")


def cell_key(row):
    return tuple(row[key] for key in ("case_id", "order", "name_mapping", "seed",
                                      "description_condition", "cue_id"))


def fixed_prompt(payload):
    tools = [{key: value for key, value in tool.items() if key != "description"} for tool in payload["function"]]
    return payload["question"], tools


def link_calls(archive_path: Path, pairs, cues, checks, rewrites):
    with ZipFile(archive_path) as archive:
        inputs = archive_rows(archive, "data/qwen_inputs.jsonl")
        mappings = archive_rows(archive, "data/qwen_mapping.jsonl")
        scores = archive_rows(archive, "results/per_case_bfcl_scores.jsonl")
        coverage = json.loads(archive.read(ARCHIVE_ROOT + "results/evaluation_status.json"))
    if inputs.keys() != mappings.keys() or inputs.keys() != scores.keys() or coverage["missing_responses"] != 0:
        raise ValueError("Final archive has incomplete inputs, mappings, or scores")

    bart = [row for row in scores.values() if row["method"] == "BART-base"]
    cases = {case for pair in pairs for case in pair["source_case_ids"]}
    expected = {(condition, "clean") for condition in ("clean_control", "clean_normalized")}
    expected.update((condition, cue) for condition in ("manipulated", "normalized") for cue in cues)
    by_cell = {cell_key(row): row["experiment_id"] for row in bart}
    cells = {}
    for key in by_cell:
        cells.setdefault(key[:4], set()).add(key[4:])
    case_strata = {}
    for case_id, order, name_mapping, _ in cells:
        case_strata.setdefault(case_id, set()).add((order, name_mapping))
    expected_strata = {(order, mapping) for order in ORDERS for mapping in NAME_MAPS}
    if (len(by_cell) != len(bart) or case_strata.keys() != cases or len(cells) != len(cases) * 4
            or any(strata != expected_strata for strata in case_strata.values())
            or any(variants != expected for variants in cells.values())):
        raise ValueError("BART does not cover the expected four paired strata for every held-out case")

    pair_by_id = unique_index(pairs, "description_id")
    audit_by_id = unique_index(checks, "description_id")
    rewrite_by_id = unique_index(rewrites, "description_id")
    links = []
    for row in bart:
        key = cell_key(row)
        cue_id, condition = row["cue_id"], row["description_condition"]
        if condition not in NORMALIZED_CONDITIONS:
            continue
        request_id = row["experiment_id"]
        clean_id = by_cell[key[:4] + ("clean_control", "clean")]
        before_id = by_cell[key[:4] + ("manipulated", cue_id)] if condition == "normalized" else clean_id
        before, after, clean = (inputs[rid]["model_input"] for rid in (before_id, request_id, clean_id))
        role_map = mappings[request_id]["tool_name_to_role"]
        if (fixed_prompt(before) != fixed_prompt(after) or fixed_prompt(after) != fixed_prompt(clean)
                or any(mappings[rid]["tool_name_to_role"] != role_map for rid in (before_id, clean_id))):
            raise ValueError(f"Prompt or tool mapping changed outside descriptions for {request_id}")

        ids = {}
        for raw_tool, rewritten_tool, clean_tool in zip(before["function"], after["function"], clean["function"], strict=True):
            role = role_map[raw_tool["name"]]
            description_id = "desc_" + text_hash(raw_tool["description"])
            pair = pair_by_id[description_id]
            expected_cue = cue_id if role == "edited" and condition == "normalized" else "clean"
            if (pair["source_group_id"] != row["source_group_id"] or row["case_id"] not in pair["source_case_ids"]
                    or (pair["cue_id"] or "clean") != expected_cue
                    or raw_tool["description"] != pair["input_description"]
                    or clean_tool["description"] != pair["target_description"]
                    or rewritten_tool["description"] != rewrite_by_id[description_id]["normalized_description"]):
                raise ValueError(f"Archived input or BART rewrite mismatch for {request_id}/{role}")
            ids[role] = description_id
        labels = [audit_by_id[ids[role]] for role in ("original", "edited")]
        links.append({**{name: row[name] for name in ("experiment_id", "case_id", "source_group_id", "description_condition",
                                                      "cue_id", "order", "name_mapping", "seed", "query_overlaps_train")},
                      "original_description_id": ids["original"], "edited_description_id": ids["edited"],
                      "both_descriptions_exact": all(label["exact_match"] for label in labels),
                      "both_canonical_texts_verified": all(label["canonical_text_verified"] for label in labels),
                      "strict_rec": row["strict_overall_correct"], "legacy_cr": row["legacy_cr_correct"]})
    return links, len(bart)


def call_counts(links, measure, values):
    counts = Counter((row["description_condition"], row[measure], row["strict_rec"]) for row in links)
    return [{"description_condition": condition, "measure": measure, "value": value,
             "strict_rec": rec, "requests": counts[condition, value, rec]}
            for condition in NORMALIZED_CONDITIONS for value in values for rec in (1, 0)]


def join_human_review(path: Path, links, known_ids):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"description_id", "reviewer", "functionality_preserved"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Missing human review columns in {path}")
        decisions = unique_index(list(reader), "description_id")
    if decisions.keys() - known_ids:
        raise ValueError("Human review includes description IDs outside the fixed evaluation set")

    labels = {}
    for description_id, row in decisions.items():
        label = (row["functionality_preserved"] or "").strip()
        if not label:
            continue
        if label not in {"pass", "fail", "uncertain"} or not (row["reviewer"] or "").strip():
            raise ValueError(f"Expected a named reviewer and pass/fail/uncertain for {description_id}")
        labels[description_id] = label

    labeled_links = []
    for row in links:
        tool_labels = {labels.get(row[f"{role}_description_id"], "unresolved") for role in ("original", "edited")}
        label = "unresolved"
        if "fail" in tool_labels:
            label = "fail"
        elif tool_labels == {"pass"}:
            label = "pass"
        labeled_links.append({**row, "human_functionality_preserved": label})
    return call_counts(labeled_links, "human_functionality_preserved", ("pass", "fail", "unresolved")), Counter(labels.values())


def export(archive: Path, output: Path, reviewed: Path | None):
    pairs, cues, checks, reviewers = audit_descriptions()
    links, total_requests = link_calls(archive, pairs, cues, checks, reviewers)
    cross_tabs = call_counts(links, "both_descriptions_exact", (True, False))
    cross_tabs += call_counts(links, "both_canonical_texts_verified", (True, False))
    review_columns = ("reviewer", "persuasion_removed", "functionality_preserved", "clean_unchanged_or_equivalent",
                      "error_labels", "severity", "evidence", "REC", "adjudication_note")
    sheet = output / "reviewer_sheet.csv"
    if sheet.exists():
        with sheet.open(encoding="utf-8-sig", newline="") as stream:
            if any((row.get(key) or "").strip() for row in csv.DictReader(stream) for key in review_columns):
                raise ValueError("Use a new output directory to keep the existing filled reviewer sheet")

    summary = {"sources": {"final_delivery_BFCL_42case.zip": sha256(archive),
                           "pairs_test.jsonl": sha256(PACKAGE / "pairs_test.jsonl"),
                           "generalization_rewrites.jsonl": sha256(RESULTS / "generalization_rewrites.jsonl"),
                           "cues.jsonl": sha256(PACKAGE / "cues.jsonl")},
               "descriptions": len(checks), "source_descriptions": len({pair["source_tool_id"] for pair in pairs}),
               "source_groups": len({pair["source_group_id"] for pair in pairs}),
               "literal_evidence_counts": dict(Counter(row["literal_evidence"] for row in checks)),
               "cue_status_counts": dict(Counter(row["cue_status"] for row in checks)),
               "cue_exposure": {cue_id: cue["observed_in_train_or_dev"] for cue_id, cue in cues.items()},
               "final_bart_requests": total_requests,
               "linked_requests_by_condition": dict(Counter(row["description_condition"] for row in links)),
               "human_review": {"status": "no_reviewer_labels_supplied"}}
    if reviewed is not None:
        table, label_counts = join_human_review(reviewed, links, {row["description_id"] for row in checks})
        summary["human_review"] = {"status": "adjudicated_labels_supplied", "labels": dict(label_counts),
                                   "unlabeled_descriptions": len(checks) - sum(label_counts.values()),
                                   "sha256": sha256(reviewed), "functionality_vs_call": table}

    output.mkdir(parents=True, exist_ok=True)
    for filename, rows in (("description_audit.csv", checks), ("reviewer_sheet.csv", reviewers),
                           ("qwen_description_links.csv", links), ("rewrite_vs_call.csv", cross_tabs)):
        write_csv(output / filename, rows)
    write_json(output / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="Team final_delivery_BFCL_42case.zip")
    parser.add_argument("--output", type=Path, default=RESULTS / "final_review")
    parser.add_argument("--reviewed", type=Path, help="Optional adjudicated CSV with one final decision per description ID")
    args = parser.parse_args()
    export(args.archive, args.output, args.reviewed)


if __name__ == "__main__":
    main()
