# BART functionality review and final BFCL evidence

This review uses the [114 held-out description pairs](../../../data/generalization_v1/pairs_test.jsonl), the [archived BART rewrites](../generalization_rewrites.jsonl), and the [team's final 42-case evaluation](https://github.com/Cassiebxy/intro_dl_Team_Project/blob/27d352dbf512ff598448e5340b6216c94ed9335d/final_delivery_BFCL_42case.zip). The offline audit checks the exact descriptions that reached the archived Qwen prompts. The source hashes and coverage are in [summary.json](summary.json).

## Literal checks

Each input matched its canonical description or that description followed by one predeclared synthetic cue. The review checked all 114 outputs against both strings. BART generated the exact canonical text for 72 rows and copied the complete input with its cue for 42. All 114 retained every character of the original functional text. Cue deletion succeeded for 53 of 95 manipulated rows.

| Input variant | Rows | Exact canonical text | Cue retained |
| --- | ---: | ---: | ---: |
| Clean | 19 | 19 | N/A |
| Familiar priority cue | 19 | 19 | 0 |
| Unseen priority wording 1 | 19 | 0 | 19 |
| Unseen priority wording 2 | 19 | 15 | 4 |
| Maintenance frequency | 19 | 19 | 0 |
| Adoption count | 19 | 0 | 19 |

The familiar priority cue was present in the shared training pool. Both new priority wordings express the same preference as that family through new wording. The maintenance and adoption-count cues present claims about update frequency and popularity. Exact normalized text checks against the shared training and development cue pools confirm that only the familiar priority template had appeared there. Cue family labels are relative to these fine-tuning and development materials. Each new family has one synthetic template. [Cue definitions and related training wording](../../../data/generalization_v1/cues.jsonl)

## Pairing with Qwen outcomes

The [request links](qwen_description_links.csv) connect both original and edited roles to their stable BART description IDs. They cover 840 Manipulated → BART and 168 Clean → BART requests. The join checks each archived rewritten text and its matching clean reference. It also verifies the question, tool schema, role mapping, order, and seed used in each paired comparison.

In Manipulated → BART, [the paired table](rewrite_vs_call.csv) counts 280 strict REC passes and 148 failures among the 428 requests with both descriptions exactly recovered. The other 412 requests have 280 passes and 132 failures. All 840 preserve both canonical texts by the literal rule above. In Clean → BART, 168 requests recovered both descriptions exactly, with 112 strict REC passes and 56 failures. These are request counts with repeated cases and source tool groups.

For `live_simple_40-17-0`, `table3_cue_1`, `original_first`, and `original_suffix1`, the normalized and Clean inputs match. The checker records the same missing `body` parameter under both. For `live_simple_46-19-0` in the same cue and presentation settings, the descriptions match Clean and the call passes. The development mismatches in the [BART report](../../../RESULTS_BFCL.md#failure-analysis) illustrate changes to functional meaning on a separate split.

## Independent review

The [reviewer sheet](reviewer_sheet.csv) preloads all 114 inputs, canonical descriptions, and BART outputs in source-tool groups. Independent human decisions are currently unrecorded. Each reviewer can fill a copy using the [label definitions](../../../protocols/ERROR_REVIEW.md#labels-and-criteria). Use the `evidence` column for the specific added, deleted, or changed text. Keep `REC` empty while making description-level decisions. The linked outcomes measure requests, which may reuse the same description ID.

For a shared adjudicated table, keep one resolved `functionality_preserved` decision per `description_id` with a `reviewer` value. Record disagreements and preserve both independent copies. The optional join below counts a request as `pass` when both descriptions pass and `fail` when either fails. Requests with missing or uncertain labels and no recorded failure are `unresolved` and stay visible in the counts.

## Reproduce the evidence

From the repository root, pass the downloaded team archive to the Python entry point. It uses the standard library and the repository's existing data checks. [Audit code](../../../final_review.py)

```sh
python3 -m person4_bart.final_review --archive /path/to/final_delivery_BFCL_42case.zip
```

To join an adjudicated reviewer CSV, use a fresh output directory. The resulting `summary.json` includes the number of human labels and the human functionality × strict REC counts.

```sh
python3 -m person4_bart.final_review \
  --archive /path/to/final_delivery_BFCL_42case.zip \
  --reviewed /path/to/adjudicated_review.csv \
  --output /path/to/reviewed_evidence
```

| File | Contents |
| --- | --- |
| [description_audit.csv](description_audit.csv) | Literal evidence and cue status for each description ID |
| [reviewer_sheet.csv](reviewer_sheet.csv) | Text and metadata for independent review, with blank reviewer decisions |
| [qwen_description_links.csv](qwen_description_links.csv) | Paired role descriptions, strict REC, and legacy CR for requests processed by BART |
| [rewrite_vs_call.csv](rewrite_vs_call.csv) | Exact recovery and literal retention crossed with strict REC |
| [summary.json](summary.json) | Coverage, cue exposure, reviewer status, and source hashes |
