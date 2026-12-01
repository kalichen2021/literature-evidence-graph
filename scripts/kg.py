#!/usr/bin/env python3
"""Deterministic evidence-graph utilities. No scientific claims are generated here."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
import platform
import unicodedata
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

PREDICATES = {
    "uses", "compares", "outperforms", "supports", "contradicts",
    "reports_value", "evaluates", "calibrated_on", "has_condition",
    "measured_on", "predicts", "based_on", "investigates",
}
TEXT_KEYS = ("text", "content", "paragraph_text")
ID_KEYS = ("paragraph_id", "paragraphId", "jats_id", "id")
MISSING_ID_HANDOFF = "请用环境 pdf/JATS 工具补充显式 paragraph_id，或将文本改写为带 ID 的 JSON 后再构建；脚本不会自动编号或伪造来源定位"


def load_json(path: str | Path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def dump_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip()


def normalize_doi(value) -> str:
    text = norm(str(value or "")).casefold()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return re.sub(r"^doi:\s*", "", text)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def issue(code: str, message: str, item_id: str = "", severity: str = "error"):
    return {"code": code, "message": message, "item_id": item_id, "severity": severity}


def document_paragraphs(document, fallback_source: str, source_file: str):
    """Harvest explicit paragraph records without merging document metadata."""
    root = document if isinstance(document, dict) else {}
    root_source = str(root.get("source_id") or root.get("doi") or fallback_source)
    metadata = {
        "source_id": root_source,
        "doi": root.get("doi") if root_source == fallback_source or root.get("doi") else None,
        "title": root.get("title"),
        "authors": root.get("authors"),
        "source_file": source_file,
    }
    rows = []
    skipped = []

    def walk(value, source_id: str, section: str = ""):
        if isinstance(value, dict):
            local_source = str(value.get("source_id") or source_id)
            local_section = str(value.get("section") or value.get("section_title") or section)
            text = next((value[k] for k in TEXT_KEYS if isinstance(value.get(k), str)), None)
            paragraph_id = next((value[k] for k in ID_KEYS if value.get(k) is not None), None)
            if text is not None and paragraph_id is not None and norm(text):
                rows.append({
                    "source_id": local_source,
                    "paragraph_id": str(paragraph_id),
                    "text": text,
                    "section": local_section or None,
                    "locator": value.get("locator") or value.get("figure") or value.get("table"),
                })
            elif text is not None and norm(text):
                skipped.append({
                    "source_id": local_source,
                    "source_file": source_file,
                    "section": local_section or None,
                    "reason": "missing_explicit_paragraph_id",
                    "message": MISSING_ID_HANDOFF,
                })
            for key, child in value.items():
                if key not in TEXT_KEYS and isinstance(child, (dict, list)):
                    walk(child, local_source, local_section)
        elif isinstance(value, list):
            for child in value:
                walk(child, source_id, section)

    walk(document, root_source)
    return metadata, rows, skipped


def inspect_corpus(input_dir: Path, output: Path) -> dict:
    preferred = [input_dir / "primary-material.json", input_dir / "secondary-material.json"]
    challenge_mode = (input_dir / "case.json").exists()
    diagnostics = []
    case_data = {}
    if challenge_mode:
        try:
            case_data = load_json(input_dir / "case.json")
        except Exception as exc:
            diagnostics.append(issue("case_parse_error", str(exc), "case.json"))
    if challenge_mode:
        files = [path for path in preferred if path.exists()]
        for path in preferred:
            if not path.exists():
                diagnostics.append(issue("required_source_missing", f"Required independent paper is missing: {path.name}", path.name))
    elif all(path.exists() for path in preferred):
        files = preferred
    else:
        excluded = {"case.json", "corpus-manifest.json", "material.json"}
        files = sorted(path for path in input_dir.glob("*.json") if path.name not in excluded)
    manifest_path = input_dir / "corpus-manifest.json"
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = load_json(manifest_path)
        except Exception as exc:
            diagnostics.append(issue("manifest_parse_error", str(exc), manifest_path.name))
    elif challenge_mode:
        diagnostics.append(issue("manifest_missing", "corpus-manifest.json is required for the fixed two-paper case", manifest_path.name))
    manifest_records = manifest.get("documents", manifest.get("papers", [])) if isinstance(manifest, dict) else []
    if not isinstance(manifest_records, list):
        diagnostics.append(issue("manifest_structure_error", "manifest documents/papers must be an array"))
        manifest_records = []
    sources, paragraphs = [], []
    skipped_records = []
    seen_files = set()
    for path in files:
        if not path.exists() or path in seen_files:
            continue
        seen_files.add(path)
        try:
            document = load_json(path)
        except Exception as exc:
            diagnostics.append(issue("source_parse_error", f"{path.name}: {exc}", path.name))
            continue
        metadata, rows, skipped = document_paragraphs(document, path.stem, path.name)
        metadata["sha256"] = sha256_file(path)
        metadata["paragraph_count"] = len(rows)
        metadata["skipped_paragraph_count"] = len(skipped)
        skipped_records.extend(skipped)
        if path.name == "primary-material.json":
            for field in ("doi", "title", "authors"):
                if not metadata.get(field) and case_data.get(field) is not None:
                    metadata[field] = case_data[field]
            if metadata["source_id"] == path.stem and (case_data.get("source_id") or case_data.get("doi")):
                metadata["source_id"] = str(case_data.get("source_id") or case_data.get("doi"))
        matched = next((record for record in manifest_records if record.get("file") == path.name or (record.get("source_id") and record.get("source_id") == metadata["source_id"])), None)
        if matched:
            for field in ("source_id", "doi", "title", "authors"):
                expected = matched.get(field)
                observed = metadata.get(field)
                if expected is not None and (observed is None or observed == "" or observed == []):
                    metadata[field] = expected
                    observed = expected
                if expected is not None and field == "doi":
                    if normalize_doi(expected) != normalize_doi(observed):
                        diagnostics.append(issue("manifest_metadata_mismatch", "DOI differs between manifest and paper", metadata["source_id"]))
                elif expected is not None and field in {"source_id", "title"}:
                    if norm(str(expected)).casefold() != norm(str(observed)).casefold():
                        diagnostics.append(issue("manifest_metadata_mismatch", f"{field} differs between manifest and paper", metadata["source_id"]))
                elif expected is not None and field == "authors" and expected != observed:
                    diagnostics.append(issue("manifest_metadata_mismatch", "authors differ between manifest and paper", metadata["source_id"]))
            if matched.get("sha256") and str(matched["sha256"]).casefold() != metadata["sha256"].casefold():
                diagnostics.append(issue("manifest_hash_mismatch", "Declared file SHA-256 differs from actual material", metadata["source_id"]))
            metadata["license"] = matched.get("license")
            declared_source_hash = matched.get("source_hash") or matched.get("source_sha256")
            metadata["manifest_source_hash"] = declared_source_hash
            metadata["source_hash_verified"] = None
            if declared_source_hash:
                reference_name = matched.get("hash_file") or matched.get("source_file") or matched.get("source_path")
                reference_path = input_dir / reference_name if reference_name else None
                if reference_path and reference_path.is_file():
                    actual_source_hash = sha256_file(reference_path)
                    metadata["source_hash_verified"] = actual_source_hash.casefold() == str(declared_source_hash).casefold()
                    if not metadata["source_hash_verified"]:
                        diagnostics.append(issue("manifest_source_hash_mismatch", "Declared source hash differs from the referenced source file", metadata["source_id"]))
                else:
                    diagnostics.append(issue("source_hash_not_verified", "source_hash is recorded but its reference file/algorithm is unspecified; Agent must verify it separately", metadata["source_id"], "warning"))
            if challenge_mode and not matched.get("license"):
                diagnostics.append(issue("manifest_license_missing", "Redistribution license is not declared", metadata["source_id"]))
        elif challenge_mode:
            diagnostics.append(issue("manifest_source_missing", "Paper is not declared in corpus-manifest.json", metadata["source_id"]))
        for row in rows:
            row["source_id"] = metadata["source_id"]
        for row in skipped:
            row["source_id"] = metadata["source_id"]
        if not rows:
            diagnostics.append(issue("empty_source", "Paper has no explicitly identified text paragraphs", metadata["source_id"]))
        sources.append(metadata)
        paragraphs.extend(rows)
        diagnostics.extend(issue("paragraph_skipped", row["message"], row["source_id"], "warning") | {"reason": row["reason"], "source_file": row["source_file"], "section": row["section"]} for row in skipped)
    source_ids = [source["source_id"] for source in sources]
    if len(source_ids) != len(set(source_ids)):
        diagnostics.append(issue("duplicate_source_id", "Independent papers must have distinct source_id values"))
    nonnull_dois = [normalize_doi(source.get("doi")) for source in sources if source.get("doi")]
    if len(nonnull_dois) != len(set(nonnull_dois)):
        diagnostics.append(issue("duplicate_doi", "Independent papers cannot share the same DOI"))
    if challenge_mode and len(sources) != 2:
        diagnostics.append(issue("two_sources_required", f"Expected two parseable independent papers, found {len(sources)}"))
    unique = []
    seen = set()
    for row in paragraphs:
        key = (row["source_id"], row["paragraph_id"])
        if key in seen:
            diagnostics.append(issue("duplicate_paragraph_id", "Duplicate source/paragraph key is ambiguous", f"{key[0]}:{key[1]}"))
            continue
        seen.add(key)
        unique.append(row)
    skip_reason_counts = {}
    for row in skipped_records:
        skip_reason_counts[row["reason"]] = skip_reason_counts.get(row["reason"], 0) + 1
    index = {
        "schema_version": "1.1",
        "generated_at": now(),
        "sources": sources,
        "paragraphs": unique,
        "skipped_paragraph_count": len(skipped_records),
        "skip_reason_counts": dict(sorted(skip_reason_counts.items())),
        "skipped_paragraphs": skipped_records,
        "warnings": diagnostics,
        "manifest_sha256": sha256_file(manifest_path) if manifest_path.exists() and manifest else None,
        "input_note": "Paragraph IDs are source-native identifiers; they are not inferred PDF pages.",
    }
    dump_json(output, index)
    return index


def evidence_lookup(corpus: dict):
    sources = {str(item["source_id"]): item for item in corpus.get("sources", [])}
    paragraphs = {(str(item["source_id"]), str(item["paragraph_id"])): item for item in corpus.get("paragraphs", [])}
    return sources, paragraphs


def validate_evidence(items, sources, paragraphs, owner_id: str):
    valid, problems = [], []
    if not isinstance(items, list):
        return [], [issue("invalid_evidence_array", "Evidence must be an array of objects", owner_id)]
    for position, evidence in enumerate(items):
        evidence_id = f"{owner_id}:evidence[{position}]"
        if not isinstance(evidence, dict):
            problems.append(issue("invalid_evidence", "Evidence entry must be an object", evidence_id))
            continue
        source_id = str(evidence.get("source_id", ""))
        paragraph_id = str(evidence.get("paragraph_id", ""))
        quote = evidence.get("quote", "")
        if source_id not in sources:
            problems.append(issue("unknown_source", "Evidence source_id is absent from this paper corpus", evidence_id))
            continue
        paragraph = paragraphs.get((source_id, paragraph_id))
        if paragraph is None:
            problems.append(issue("unknown_paragraph", "Paragraph does not exist under the stated independent source_id", evidence_id))
            continue
        if not isinstance(quote, str) or not norm(quote):
            problems.append(issue("empty_quote", "Evidence quote is empty", evidence_id))
            continue
        if norm(quote) not in norm(paragraph["text"]):
            problems.append(issue("quote_mismatch", "Quote is not an exact whitespace/NFKC-normalized substring of the cited paragraph", evidence_id))
            continue
        checked = dict(evidence)
        checked["locator"] = evidence.get("locator") or paragraph.get("section") or paragraph.get("locator") or f"JATS paragraph {paragraph_id}"
        checked["locator_type"] = "source_native_paragraph_id"
        checked["quote_verified"] = True
        valid.append(checked)
    if not valid:
        problems.append(issue("no_valid_evidence", "Item has no valid source-native evidence", owner_id))
    return valid, problems


NUMBER_PATTERN = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?"
NUMBER_RE = re.compile(NUMBER_PATTERN)
NUMERIC_KEY_HINTS = {
    "value", "cycles", "temperature", "temp", "count", "number", "amount",
    "rate", "stress", "strain", "time", "depth", "score", "accuracy",
    "precision", "recall", "threshold", "size", "concentration", "pressure",
    "energy", "power", "force", "distance", "duration", "frequency", "dose",
    "mass", "weight", "volume", "predicted", "measured",
}
NEGATION_BY_PREDICATE = {
    "outperforms": re.compile(r"\b(?:not|never|no)\s+(?:[\w-]+\s+){0,3}outperform\w*", re.IGNORECASE),
    "supports": re.compile(r"\b(?:not|never|no)\s+(?:[\w-]+\s+){0,3}support\w*", re.IGNORECASE),
    "contradicts": re.compile(r"\b(?:not|never|no)\s+(?:[\w-]+\s+){0,3}contradict\w*", re.IGNORECASE),
}


def numeric_qualifier_values(value, path=""):
    """Yield numeric qualifiers without interpreting their scientific meaning."""
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield from numeric_qualifier_values(child, child_path)
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            yield from numeric_qualifier_values(child, f"{path}[{index}]")
        return
    if value is None or isinstance(value, bool):
        return
    key = re.sub(r"[^a-z0-9]", "", path.rsplit(".", 1)[-1].casefold())
    numeric_key = any(hint in key for hint in NUMERIC_KEY_HINTS)
    if isinstance(value, (int, float)):
        yield path, value
    elif isinstance(value, str):
        text = norm(value)
        starts_numeric = bool(re.match(r"^\s*[+-]?(?:\d|\.\d)", text))
        if (numeric_key or starts_numeric) and NUMBER_RE.search(text):
            for match in NUMBER_RE.finditer(text):
                yield path, match.group(0)


def numeric_text_variants(value) -> set[str]:
    text = norm(str(value))
    variants = {text, text.replace(",", "")}
    try:
        number = float(text.replace(",", ""))
    except (TypeError, ValueError):
        return variants
    if number.is_integer():
        integer = int(number)
        variants.update({str(integer), f"{integer:,}"})
    else:
        variants.add(format(number, ".15g"))
    return {variant for variant in variants if variant}


def numeric_qualifier_warnings(edge_id: str, qualifiers: dict, evidence: list[dict], paragraphs: dict):
    warnings = []
    contexts = []
    for entry in evidence:
        paragraph = paragraphs.get((str(entry.get("source_id")), str(entry.get("paragraph_id"))))
        if not paragraph:
            continue
        paragraph_text = norm(paragraph.get("text", ""))
        quote = norm(entry.get("quote", ""))
        start = paragraph_text.find(quote)
        if start < 0:
            continue
        context = paragraph_text[max(0, start - 120):min(len(paragraph_text), start + len(quote) + 120)]
        contexts.append((entry, context))
    for path, numeric_value in numeric_qualifier_values(qualifiers):
        found = False
        for _, context in contexts:
            for variant in numeric_text_variants(numeric_value):
                if re.search(rf"(?<![\w.]){re.escape(variant)}(?![\w.])", context, flags=re.IGNORECASE):
                    found = True
                    break
            if found:
                break
        if not found:
            warning = issue(
                "numeric_qualifier_not_near_quote",
                "Numeric qualifier was not found within 120 characters of any validated quote; manually verify the value, unit, sample, and condition",
                edge_id,
                "warning",
            )
            warning.update({"qualifier_path": path, "expected_numeric": str(numeric_value), "context_window_characters": 120})
            warnings.append(warning)
    return warnings


def negated_relation_evidence(predicate: str, evidence: list[dict]) -> list[dict]:
    pattern = NEGATION_BY_PREDICATE.get(predicate)
    if not pattern:
        return []
    return [entry for entry in evidence if pattern.search(entry.get("quote", ""))]


def contract_fields(case: dict):
    contract = case.get("output_contract", {})
    if isinstance(contract, list):
        return [str(item.get("name", item.get("path", ""))) if isinstance(item, dict) else str(item) for item in contract]
    if not isinstance(contract, dict):
        return []
    properties = contract.get("properties")
    if isinstance(properties, dict):
        fields = list(properties)
        required = contract.get("required", [])
        if isinstance(required, list):
            fields.extend(str(item) for item in required if item not in fields)
        return fields
    for key in ("required_fields", "required", "fields"):
        value = contract.get(key)
        if isinstance(value, list):
            return [str(item.get("name", item.get("path", ""))) if isinstance(item, dict) else str(item) for item in value]
        if isinstance(value, dict):
            return list(value)
    reserved = {"type", "title", "description", "additionalProperties", "$schema"}
    return [key for key, value in contract.items() if key not in reserved and isinstance(value, (str, dict))]


def contract_field_present(result: dict, field: str) -> bool:
    current = result
    for part in field.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    if current is None or (isinstance(current, str) and not current.strip()):
        return False
    optional_empty = {"uncertainties", "conflicts", "alignment_decisions", "alignment_candidates", "id_redirects"}
    if isinstance(current, (list, dict)) and not current and field.split(".")[-1] not in optional_empty:
        return False
    return True


def set_nested_path(result: dict, path: str, value) -> None:
    parts = path.split(".")
    current = result
    for part in parts[:-1]:
        existing = current.get(part)
        if not isinstance(existing, dict):
            existing = {}
            current[part] = existing
        current = existing
    current[parts[-1]] = value


def graph_markdown(graph: dict) -> str:
    lines = ["# Evidence graph", "", f"Status: **{graph['status']}**", "", "## Nodes", ""]
    for node in graph["nodes"]:
        lines.append(f"### {node['node_id']} — {node['name']}")
        lines.append(f"Type: `{node['entity_type']}`; scope: `{node['scope']}`; aliases: {', '.join(node.get('aliases', [])) or 'none'}.")
        for evidence in node["evidence"]:
            lines.append(f"- `{evidence['source_id']}` / `{evidence['paragraph_id']}`: “{evidence['quote']}”")
        lines.append("")
    lines.extend(["## Edges", ""])
    for edge in graph["edges"]:
        qualifiers = json.dumps(edge.get("qualifiers", {}), ensure_ascii=False, sort_keys=True)
        lines.append(f"### {edge['edge_id']}: {edge['subject_id']} —{edge['predicate']}→ {edge['object_id']}")
        lines.append(f"Claim: `{edge['claim_status']}`; polarity: `{edge['polarity']}`; strength: `{edge['evidence_strength']}`; qualifiers: `{qualifiers}`.")
        for evidence in edge["evidence"]:
            lines.append(f"- `{evidence['source_id']}` / `{evidence['paragraph_id']}`: “{evidence['quote']}”")
        lines.append("")
    return "\n".join(lines)


def export_graphml(path: Path, graph: dict) -> None:
    root = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    for domain, attr, name in (("node", "label", "label"), ("node", "json", "payload"), ("edge", "json", "payload")):
        ET.SubElement(root, "key", id=f"{domain}_{attr}", **{"for": domain}, **{"attr.name": name, "attr.type": "string"})
    container = ET.SubElement(root, "graph", id="evidence_graph", edgedefault="directed")
    for node in graph["nodes"]:
        element = ET.SubElement(container, "node", id=node["node_id"])
        ET.SubElement(element, "data", key="node_label").text = node["name"]
        ET.SubElement(element, "data", key="node_json").text = json.dumps(node, ensure_ascii=False)
    for edge in graph["edges"]:
        element = ET.SubElement(container, "edge", id=edge["edge_id"], source=edge["subject_id"], target=edge["object_id"])
        ET.SubElement(element, "data", key="edge_json").text = json.dumps(edge, ensure_ascii=False)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def export_csv(output: Path, graph: dict) -> None:
    with open(output / "nodes.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["node_id", "name", "entity_type", "scope", "aliases", "evidence_json"])
        writer.writeheader()
        for node in graph["nodes"]:
            writer.writerow({**{key: node.get(key) for key in ("node_id", "name", "entity_type", "scope")},
                             "aliases": "|".join(node.get("aliases", [])),
                             "evidence_json": json.dumps(node["evidence"], ensure_ascii=False)})
    with open(output / "edges.csv", "w", encoding="utf-8-sig", newline="") as handle:
        fields = ["edge_id", "subject_id", "predicate", "object_id", "polarity", "claim_status", "evidence_strength", "qualifiers_json", "evidence_json"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for edge in graph["edges"]:
            writer.writerow({**{key: edge.get(key) for key in fields[:7]},
                             "qualifiers_json": json.dumps(edge.get("qualifiers", {}), ensure_ascii=False),
                             "evidence_json": json.dumps(edge["evidence"], ensure_ascii=False)})


def alias_forms(node: dict) -> set[str]:
    values = [node.get("name", "")] + list(node.get("aliases", []))
    return {"".join(character for character in unicodedata.normalize("NFKC", value).casefold() if character.isalnum()) for value in values if value}


def apply_alignments(nodes: list[dict], edges: list[dict], raw_alignments: list[dict], sources: dict, paragraphs: dict, preferred_ids: set[str] | None = None):
    """Apply only explicit, evidence-backed merges of compatible generic concepts."""
    preferred_ids = preferred_ids or set()
    errors = []
    by_id = {node["node_id"]: node for node in nodes}
    decisions, merge_pairs, blocked_pairs = [], [], set()
    pair_decisions = {}
    for position, raw in enumerate(raw_alignments):
        alignment_id = str(raw.get("alignment_id") or f"alignment-{position + 1}")
        left, right = raw.get("left_node_id"), raw.get("right_node_id")
        decision = raw.get("decision")
        if (decision == "already_merged" and raw.get("incremental_duplicate") is True
                and raw.get("original_decision") == "merge" and left == right and left in by_id):
            evidence, problems = validate_evidence(raw.get("evidence"), sources, paragraphs, alignment_id)
            errors.extend(problems)
            if evidence:
                record = dict(raw)
                record.update({"alignment_id": alignment_id, "evidence": evidence, "applied": False, "canonical_node_id": left})
                decisions.append(record)
            continue
        if left not in by_id or right not in by_id or left == right:
            errors.append(issue("invalid_alignment_endpoint", "Alignment requires two distinct valid nodes", alignment_id))
            continue
        if decision not in {"merge", "distinct", "uncertain"}:
            errors.append(issue("invalid_alignment_decision", "Decision must be merge, distinct, or uncertain", alignment_id))
            continue
        evidence, problems = validate_evidence(raw.get("evidence"), sources, paragraphs, alignment_id)
        errors.extend(problems)
        if not evidence:
            continue
        left_node, right_node = by_id[left], by_id[right]
        left_sources = {item["source_id"] for item in left_node.get("evidence", [])}
        right_sources = {item["source_id"] for item in right_node.get("evidence", [])}
        cited_sources = {item["source_id"] for item in evidence}
        if not (left_sources & cited_sources) or not (right_sources & cited_sources):
            errors.append(issue("alignment_evidence_incomplete", "Alignment evidence must cover both compared nodes' sources", alignment_id))
            continue
        record = dict(raw)
        record.update({"alignment_id": alignment_id, "evidence": evidence, "applied": False})
        pair = tuple(sorted((left, right)))
        if decision in pair_decisions and pair_decisions[pair] != decision:
            errors.append(issue("conflicting_alignment_decisions", "The same node pair has incompatible merge/non-merge decisions", alignment_id))
            record["rejection_reason"] = "conflicting_pair_decisions"
            if decision == "merge":
                decisions.append(record)
                continue
        pair_decisions[pair] = decision
        if decision == "merge":
            if left_node["entity_type"] != right_node["entity_type"] or left_node["scope"] != right_node["scope"]:
                errors.append(issue("unsafe_alignment", "Merge requires identical entity_type and scope", alignment_id))
                record["rejection_reason"] = "type_or_scope_mismatch"
            elif left_node["scope"] != "generic_concept":
                errors.append(issue("unsafe_instance_merge", "Study-specific or physical/data/model instances cannot be merged by alias", alignment_id))
                record["rejection_reason"] = "non_generic_scope"
            else:
                merge_pairs.append((left, right, alignment_id))
                record["applied"] = True
        elif decision in {"distinct", "uncertain"}:
            blocked_pairs.add(pair)
        decisions.append(record)

    parent = {node_id: node_id for node_id in by_id}

    def find(node_id):
        while parent[node_id] != node_id:
            parent[node_id] = parent[parent[node_id]]
            node_id = parent[node_id]
        return node_id

    for left, right, alignment_id in merge_pairs:
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            continue
        left_component = {node_id for node_id in by_id if find(node_id) == left_root}
        right_component = {node_id for node_id in by_id if find(node_id) == right_root}
        violations = [pair for pair in blocked_pairs if (pair[0] in left_component and pair[1] in right_component) or (pair[1] in left_component and pair[0] in right_component)]
        if violations:
            errors.append(issue("merge_distinct_conflict", f"A distinct/uncertain constraint blocks this component merge: {violations}", alignment_id))
            for record in decisions:
                if record["alignment_id"] == alignment_id:
                    record.update({"applied": False, "rejection_reason": "cross_component_nonmerge_constraint"})
            continue
        parent[right_root] = left_root

    groups = {}
    for node_id in by_id:
        groups.setdefault(find(node_id), []).append(node_id)
    node_map = {node_id: min(preferred_ids & set(members)) if preferred_ids & set(members) else min(members) for members in groups.values() for node_id in members}
    merged_nodes = []
    for members in sorted(groups.values(), key=lambda values: node_map[values[0]]):
        canonical = node_map[members[0]]
        combined = dict(by_id[canonical])
        aliases = set()
        member_identifiers = set()
        evidence_by_key = {}
        for member in members:
            node = by_id[member]
            aliases.update(node.get("aliases", []))
            aliases.add(node["name"])
            member_identifiers.update(node.get("member_node_ids", [member]))
            for evidence in node["evidence"]:
                key = (evidence["source_id"], evidence["paragraph_id"], evidence["quote"])
                evidence_by_key[key] = evidence
        combined["node_id"] = canonical
        combined["member_node_ids"] = sorted(member_identifiers)
        combined["aliases"] = sorted(aliases)
        combined["evidence"] = list(evidence_by_key.values())
        combined["source_ids"] = sorted({item["source_id"] for item in combined["evidence"]})
        merged_nodes.append(combined)
    for record in decisions:
        if record["decision"] == "merge" and record.get("applied"):
            record["canonical_node_id"] = node_map[record["left_node_id"]]
    mapped_edges = []
    for raw in edges:
        edge = dict(raw)
        edge["subject_id"] = node_map[edge["subject_id"]]
        edge["object_id"] = node_map[edge["object_id"]]
        mapped_edges.append(edge)

    explicit = {tuple(sorted((record["left_node_id"], record["right_node_id"]))): record["decision"] for record in decisions}
    candidates = []
    ordered = sorted(by_id.values(), key=lambda node: node["node_id"])
    for index, left in enumerate(ordered):
        left_sources = {item["source_id"] for item in left["evidence"]}
        for right in ordered[index + 1:]:
            if left["entity_type"] != right["entity_type"]:
                continue
            right_sources = {item["source_id"] for item in right["evidence"]}
            if left_sources & right_sources or not (left_sources | right_sources):
                continue
            shared = alias_forms(left) & alias_forms(right)
            if not shared:
                continue
            pair = tuple(sorted((left["node_id"], right["node_id"])))
            candidates.append({
                "candidate_id": "candidate-" + hashlib.sha256("|".join(pair).encode()).hexdigest()[:12],
                "left_node_id": pair[0], "right_node_id": pair[1],
                "shared_normalized_aliases": sorted(shared), "decision": explicit.get(pair, "needs_review"),
                "automatic_merge": False,
            })
    return merged_nodes, mapped_edges, decisions, candidates, errors


def canonicalize_candidates(candidates: list[dict], alignments: list[dict], nodes: list[dict]):
    member_to_canonical = {member: node["node_id"] for node in nodes for member in node.get("member_node_ids", [node["node_id"]])}
    decision_by_pair = {}
    for record in alignments:
        left = member_to_canonical.get(record.get("left_node_id"), record.get("left_node_id"))
        right = member_to_canonical.get(record.get("right_node_id"), record.get("right_node_id"))
        decision = record.get("decision")
        if decision == "merge" and not record.get("applied"):
            decision = "uncertain"
        decision_by_pair[tuple(sorted((left, right)))] = decision
    grouped = {}
    for candidate in candidates:
        original_pair = (candidate["left_node_id"], candidate["right_node_id"])
        left = member_to_canonical.get(original_pair[0], original_pair[0])
        right = member_to_canonical.get(original_pair[1], original_pair[1])
        pair = tuple(sorted((left, right)))
        record = grouped.setdefault(pair, {"left_node_id": pair[0], "right_node_id": pair[1], "shared_normalized_aliases": set(), "original_pairs": set(), "candidate_decisions": set()})
        record["shared_normalized_aliases"].update(candidate.get("shared_normalized_aliases", []))
        record["original_pairs"].add(tuple(sorted(original_pair)))
        decision = decision_by_pair.get(pair, candidate.get("decision", "needs_review"))
        if left == right and pair not in decision_by_pair:
            decision = "merge"
        record["candidate_decisions"].add(decision)
    result = []
    for pair, record in sorted(grouped.items()):
        decisions = record["candidate_decisions"]
        decision = "distinct" if "distinct" in decisions else ("uncertain" if "uncertain" in decisions else ("merge" if "merge" in decisions else ("already_merged" if "already_merged" in decisions else "needs_review")))
        digest = hashlib.sha256("|".join(pair).encode()).hexdigest()[:12]
        result.append({
            "candidate_id": f"candidate-{digest}", "left_node_id": pair[0], "right_node_id": pair[1],
            "shared_normalized_aliases": sorted(record["shared_normalized_aliases"]),
            "original_pairs": [list(pair_value) for pair_value in sorted(record["original_pairs"])],
            "decision": decision, "resolved_same_canonical": pair[0] == pair[1], "automatic_merge": False,
        })
    return result


def validate_auxiliary(extraction: dict, sources: dict, paragraphs: dict, valid_edge_ids: set[str]):
    errors, uncertainties, conflicts = [], [], []
    for position, raw in enumerate(extraction.get("uncertainties", [])):
        item_id = str(raw.get("uncertainty_id") or f"uncertainty-{position + 1}")
        evidence, problems = validate_evidence(raw.get("evidence"), sources, paragraphs, item_id)
        errors.extend(problems)
        if evidence:
            uncertainties.append(dict(raw) | {"uncertainty_id": item_id, "evidence": evidence})
    for position, raw in enumerate(extraction.get("conflicts", [])):
        item_id = str(raw.get("conflict_id") or f"conflict-{position + 1}")
        edge_ids = raw.get("edge_ids", [])
        if not edge_ids or any(edge_id not in valid_edge_ids for edge_id in edge_ids):
            errors.append(issue("invalid_conflict_edge", "Conflict must reference retained edges", item_id))
            continue
        record = dict(raw)
        record["conflict_id"] = item_id
        record["evidence"] = raw.get("evidence", [])
        conflicts.append(record)
    return uncertainties, conflicts, errors


def query_evidence(nodes: list[dict], edges: list[dict]):
    bundle = {}
    for node in nodes:
        for evidence in node.get("evidence", []):
            key = (evidence["source_id"], evidence["paragraph_id"], evidence["quote"])
            record = bundle.setdefault(key, dict(evidence) | {"node_ids": set(), "edge_ids": set()})
            record["node_ids"].add(node["node_id"])
    for edge in edges:
        for evidence in edge.get("evidence", []):
            key = (evidence["source_id"], evidence["paragraph_id"], evidence["quote"])
            record = bundle.setdefault(key, dict(evidence) | {"node_ids": set(), "edge_ids": set()})
            record["edge_ids"].add(edge["edge_id"])
    result = []
    for key in sorted(bundle):
        record = bundle[key]
        record["node_ids"] = sorted(record["node_ids"])
        record["edge_ids"] = sorted(record["edge_ids"])
        result.append(record)
    return result


def execute_query(graph: dict, specification: dict) -> dict:
    query_id = str(specification.get("query_id", "query"))
    query_type = specification.get("type")
    parameters = specification.get("parameters", {})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    node_by_id = {node["node_id"]: node for node in nodes}
    member_to_canonical = {member: node["node_id"] for node in nodes for member in node.get("member_node_ids", [node["node_id"]])}

    def resolve(node_id):
        return member_to_canonical.get(node_id, node_id)

    selected_nodes, selected_edges, unresolved = [], [], []
    if query_type == "neighbors":
        center = resolve(parameters.get("node_id"))
        direction = parameters.get("direction", "both")
        predicate = parameters.get("predicate")
        for edge in edges:
            if predicate and edge["predicate"] != predicate:
                continue
            outgoing = edge["subject_id"] == center and direction in {"both", "out"}
            incoming = edge["object_id"] == center and direction in {"both", "in"}
            if outgoing or incoming:
                selected_edges.append(edge)
        selected_ids = set()
        if selected_edges:
            selected_ids.add(center)
            for edge in selected_edges:
                selected_ids.update((edge["subject_id"], edge["object_id"]))
        elif center in node_by_id:
            unresolved.append("The center node exists, but no neighboring edge matches the requested direction/predicate.")
        selected_nodes = [node_by_id[node_id] for node_id in sorted(selected_ids) if node_id in node_by_id]
        if center not in node_by_id:
            unresolved.append(f"Node {center!r} is not present under that canonical or member ID.")
    elif query_type == "relation":
        subject = resolve(parameters.get("subject_id")) if parameters.get("subject_id") else None
        object_id = resolve(parameters.get("object_id")) if parameters.get("object_id") else None
        for edge in edges:
            if subject and edge["subject_id"] != subject:
                continue
            if object_id and edge["object_id"] != object_id:
                continue
            if parameters.get("predicate") and edge["predicate"] != parameters["predicate"]:
                continue
            selected_edges.append(edge)
        selected_ids = {value for edge in selected_edges for value in (edge["subject_id"], edge["object_id"])}
        selected_nodes = [node_by_id[node_id] for node_id in sorted(selected_ids)]
        polarities = {edge.get("polarity", "positive") for edge in selected_edges}
        if len(polarities) > 1:
            unresolved.append("Positive and negative assertions coexist; compare qualifiers and sources rather than forming a universal conclusion.")
        if selected_edges and all(edge["claim_status"] != "own_result" or edge["evidence_strength"] != "direct" for edge in selected_edges):
            unresolved.append("No direct own-result edge supports this relation; indirect or cited claims remain unresolved.")
    elif query_type == "path":
        start = resolve(parameters.get("from_node_id"))
        target = resolve(parameters.get("to_node_id"))
        max_depth = min(int(parameters.get("max_depth", 3)), 8)
        adjacency = {}
        for edge in edges:
            adjacency.setdefault(edge["subject_id"], []).append((edge["object_id"], edge))
        for values in adjacency.values():
            values.sort(key=lambda item: (item[0], item[1]["edge_id"]))
        distances = {start: 0} if start in node_by_id else {}
        queue = deque([start]) if start in distances else deque()
        while queue:
            current = queue.popleft()
            if distances[current] >= max_depth:
                continue
            for neighbor, _ in adjacency.get(current, []):
                if neighbor not in distances:
                    distances[neighbor] = distances[current] + 1
                    queue.append(neighbor)
        paths = []
        shortest = distances.get(target)
        if shortest and shortest > 0:
            def visit(current, path_nodes, path_edges):
                if len(paths) >= 20:
                    return
                if current == target:
                    paths.append((path_nodes[:], path_edges[:]))
                    return
                for neighbor, edge in adjacency.get(current, []):
                    if distances.get(neighbor) == distances[current] + 1 and distances[neighbor] <= shortest:
                        visit(neighbor, path_nodes + [neighbor], path_edges + [edge])
            visit(start, [start], [])
        if paths:
            selected_ids = {node_id for path_nodes, _ in paths for node_id in path_nodes}
            selected_nodes = [node_by_id[node_id] for node_id in sorted(selected_ids)]
            edge_by_id = {edge["edge_id"]: edge for edge in edges}
            selected_edges = [edge_by_id[edge_id] for edge_id in sorted({edge["edge_id"] for _, path_edges in paths for edge in path_edges})]
        else:
            unresolved.append("No directed path was found within max_depth; reverse or undirected paths are not silently inferred.")
    elif query_type == "search":
        needle = str(parameters.get("text", "")).casefold()
        entity_type = parameters.get("entity_type")
        for node in nodes:
            haystack = [node.get("name", "")] + node.get("aliases", [])
            if needle and needle in "\n".join(haystack).casefold() and (not entity_type or node["entity_type"] == entity_type):
                selected_nodes.append(node)
    else:
        unresolved.append(f"Unsupported query type: {query_type!r}")
    status = "answered" if (selected_nodes or selected_edges) and not unresolved else ("unresolved" if selected_nodes or selected_edges else "no_result")
    if status == "no_result":
        unresolved.append("No graph match was found. This is not evidence that the papers negate the requested proposition.")
    return {
        "query_id": query_id,
        "question": specification.get("question", ""),
        "task_requirement": specification.get("task_requirement", ""),
        "task_quote": specification.get("task_quote", ""),
        "type": query_type,
        "parameters": parameters,
        "executed": True,
        "status": status,
        "subgraph": {"nodes": selected_nodes, "edges": selected_edges},
        "evidence": query_evidence(selected_nodes, selected_edges),
        "unresolved": unresolved,
        "counts": {"nodes": len(selected_nodes), "edges": len(selected_edges)},
    }


def validate_query_specification(specification: dict, task_text: str | None = None) -> list[str]:
    problems = []
    if not isinstance(specification, dict):
        return ["Query specification must be an object"]
    if not norm(str(specification.get("question", ""))):
        problems.append("question is required")
    if not norm(str(specification.get("task_requirement", ""))):
        problems.append("task_requirement must map the query to an actual task question")
    task_quote = norm(str(specification.get("task_quote", "")))
    if len(task_quote) < 4:
        problems.append("task_quote must copy a substantive exact phrase from task.md")
    elif task_text is not None and task_quote not in norm(task_text):
        problems.append("task_quote is not an exact normalized substring of task.md")
    query_type = specification.get("type")
    parameters = specification.get("parameters")
    if query_type not in {"neighbors", "relation", "path", "search"}:
        problems.append("type must be neighbors, relation, path, or search")
    if not isinstance(parameters, dict):
        problems.append("parameters must be an object")
        return problems

    def placeholder(value) -> bool:
        if isinstance(value, str):
            return bool(re.search(r"(?:REPLACE_[A-Z_]*|^TODO$|^PENDING$)", value, flags=re.IGNORECASE))
        if isinstance(value, dict):
            return any(placeholder(item) for item in value.values())
        if isinstance(value, list):
            return any(placeholder(item) for item in value)
        return False

    if placeholder(specification.get("query_id", "")) or placeholder(specification.get("task_requirement", "")) or placeholder(specification.get("task_quote", "")) or placeholder(parameters):
        problems.append("placeholder values are not executable queries")
    if query_type == "neighbors":
        if not parameters.get("node_id"):
            problems.append("neighbors requires node_id")
        if parameters.get("direction", "both") not in {"both", "in", "out"}:
            problems.append("neighbors direction must be both, in, or out")
    elif query_type == "relation":
        if not any(parameters.get(key) for key in ("subject_id", "object_id", "predicate")):
            problems.append("relation requires at least one subject_id, object_id, or predicate filter")
    elif query_type == "path":
        if not parameters.get("from_node_id") or not parameters.get("to_node_id"):
            problems.append("path requires from_node_id and to_node_id")
        if parameters.get("from_node_id") == parameters.get("to_node_id"):
            problems.append("path endpoints must be distinct")
        try:
            depth = int(parameters.get("max_depth", 3))
            if depth < 1 or depth > 8:
                problems.append("path max_depth must be between 1 and 8")
        except (TypeError, ValueError):
            problems.append("path max_depth must be an integer")
    elif query_type == "search" and not norm(str(parameters.get("text", ""))):
        problems.append("search requires non-empty text")
    if parameters.get("predicate") and parameters["predicate"] not in PREDICATES:
        problems.append("unknown predicate")
    return problems


def execute_queries(graph: dict, query_document: dict, task_text: str | None = None):
    specifications = query_document.get("queries", []) if isinstance(query_document, dict) else []
    if not isinstance(specifications, list):
        specifications = []
    results, errors = [], []
    seen = set()
    task_requirements = set()
    task_quotes = set()
    valid_count = 0
    for position, specification in enumerate(specifications):
        query_id = str(specification.get("query_id", "")) if isinstance(specification, dict) else ""
        validation_problems = validate_query_specification(specification, task_text)
        if not query_id or query_id in seen:
            validation_problems.append("query_id must be unique and non-empty")
        task_requirement = specification.get("task_requirement", "") if isinstance(specification, dict) else ""
        task_quote = specification.get("task_quote", "") if isinstance(specification, dict) else ""
        if norm(str(task_requirement)) in {norm(str(item)) for item in task_requirements} and norm(str(task_requirement)):
            validation_problems.append("task_requirement mappings must be distinct")
        if norm(str(task_quote)) in {norm(str(item)) for item in task_quotes} and norm(str(task_quote)):
            validation_problems.append("task_quote mappings must be distinct")
        seen.add(query_id)
        task_requirements.add(task_requirement)
        task_quotes.add(task_quote)
        if validation_problems:
            for problem in validation_problems:
                errors.append(issue("invalid_query", problem, query_id or f"query[{position}]"))
            results.append({"query_id": query_id or f"query[{position}]", "question": specification.get("question", "") if isinstance(specification, dict) else "", "task_requirement": task_requirement, "task_quote": task_quote, "executed": False, "status": "invalid", "subgraph": {"nodes": [], "edges": []}, "evidence": [], "unresolved": validation_problems, "counts": {"nodes": 0, "edges": 0}})
            continue
        valid_count += 1
        results.append(execute_query(graph, specification))
    if valid_count < 3:
        errors.append(issue("insufficient_queries", f"At least three valid, task-mapped queries are required; found {valid_count}", severity="error"))
    if valid_count >= 3 and not any(item["status"] in {"answered", "unresolved"} for item in results):
        errors.append(issue("queries_all_empty", "At least one task-mapped query must return an evidence-bearing subgraph"))
    return results, errors


def combine_with_previous(extraction: dict, previous: dict | None):
    if not previous:
        return extraction
    previous_nodes = previous.get("nodes", [])
    member_to_canonical = {member: node["node_id"] for node in previous_nodes for member in node.get("member_node_ids", [node["node_id"]])}
    current_nodes = []
    for raw in extraction.get("nodes", []):
        node = dict(raw)
        node["node_id"] = member_to_canonical.get(node["node_id"], node["node_id"])
        current_nodes.append(node)
    current_by_id = {node["node_id"]: node for node in current_nodes}
    combined_nodes = []
    for old in previous_nodes:
        current = current_by_id.pop(old["node_id"], None)
        if current is None:
            combined_nodes.append(dict(old))
            continue
        combined = dict(old) | current
        combined["aliases"] = sorted(set(old.get("aliases", [])) | set(current.get("aliases", [])))
        combined["member_node_ids"] = sorted(set(old.get("member_node_ids", [old["node_id"]])) | set(current.get("member_node_ids", [current["node_id"]])))
        evidence = {(item["source_id"], item["paragraph_id"], item["quote"]): item for item in old.get("evidence", [])}
        evidence.update({(item["source_id"], item["paragraph_id"], item["quote"]): item for item in current.get("evidence", [])})
        combined["evidence"] = list(evidence.values())
        combined_nodes.append(combined)
    combined_nodes.extend(current_by_id.values())
    current_edges = []
    for raw in extraction.get("edges", []):
        edge = dict(raw)
        edge["subject_id"] = member_to_canonical.get(edge["subject_id"], edge["subject_id"])
        edge["object_id"] = member_to_canonical.get(edge["object_id"], edge["object_id"])
        current_edges.append(edge)
    current_edge_by_id = {edge["edge_id"]: edge for edge in current_edges}
    combined_edges = []
    for old in previous.get("edges", []):
        current = current_edge_by_id.pop(old["edge_id"], None)
        if current is None:
            combined_edges.append(dict(old))
        else:
            combined = dict(old) | current
            evidence = {(item["source_id"], item["paragraph_id"], item["quote"]): item for item in old.get("evidence", [])}
            evidence.update({(item["source_id"], item["paragraph_id"], item["quote"]): item for item in current.get("evidence", [])})
            combined["evidence"] = list(evidence.values())
            combined_edges.append(combined)
    combined_edges.extend(current_edge_by_id.values())
    alignments = []
    for raw in extraction.get("alignments", []):
        alignment = dict(raw)
        original_left = alignment.get("original_left_node_id", alignment.get("left_node_id"))
        original_right = alignment.get("original_right_node_id", alignment.get("right_node_id"))
        alignment["original_left_node_id"] = original_left
        alignment["original_right_node_id"] = original_right
        for key in ("left_node_id", "right_node_id"):
            alignment[key] = member_to_canonical.get(alignment.get(key), alignment.get(key))
        alignment["canonical_left_node_id"] = alignment["left_node_id"]
        alignment["canonical_right_node_id"] = alignment["right_node_id"]
        if alignment["left_node_id"] == alignment["right_node_id"] and alignment.get("decision") == "merge":
            alignment.update({
                "original_decision": "merge",
                "decision": "already_merged",
                "applied": False,
                "rejection_reason": "already_merged_canonical",
                "incremental_duplicate": True,
                "informational": True,
            })
        alignments.append(alignment)
    return dict(extraction) | {
        "nodes": combined_nodes,
        "edges": combined_edges,
        "alignments": alignments,
        "uncertainties": previous.get("uncertainties", []) + extraction.get("uncertainties", []),
        "conflicts": previous.get("conflicts", []) + extraction.get("conflicts", []),
    }


def compute_changes(previous: dict | None, nodes: list[dict], edges: list[dict], alignments: list[dict], conflicts: list[dict]):
    if not previous:
        return [{"change_id": "initial-build", "entity_kind": "graph", "entity_id": "graph", "action": "initial_build", "details": {"nodes": len(nodes), "edges": len(edges)}}], {}
    changes = []
    current_nodes = {node["node_id"]: node for node in nodes}
    current_edges = {edge["edge_id"]: edge for edge in edges}
    redirects = {}
    for old in previous.get("nodes", []):
        old_id = old["node_id"]
        current = current_nodes.get(old_id)
        if current:
            action = "unchanged" if old == current else "updated"
        else:
            target = next((node["node_id"] for node in nodes if old_id in node.get("member_node_ids", [])), None)
            if target:
                redirects[old_id] = target
                action = "merged"
                current = current_nodes[target]
            else:
                action = "removed"
        changes.append({"change_id": f"node:{old_id}", "entity_kind": "node", "entity_id": old_id, "action": action, "new_id": current["node_id"] if current else None})
    previous_node_ids = {node["node_id"] for node in previous.get("nodes", [])}
    for node_id in sorted(set(current_nodes) - previous_node_ids):
        changes.append({"change_id": f"node:{node_id}", "entity_kind": "node", "entity_id": node_id, "action": "added", "new_id": node_id})
    previous_edges = {edge["edge_id"]: edge for edge in previous.get("edges", [])}
    for edge_id, old in previous_edges.items():
        current = current_edges.get(edge_id)
        action = "removed" if current is None else ("unchanged" if old == current else "updated")
        changes.append({"change_id": f"edge:{edge_id}", "entity_kind": "edge", "entity_id": edge_id, "action": action, "new_id": edge_id if current else None})
    for edge_id in sorted(set(current_edges) - set(previous_edges)):
        changes.append({"change_id": f"edge:{edge_id}", "entity_kind": "edge", "entity_id": edge_id, "action": "added", "new_id": edge_id})
    for alignment in alignments:
        if alignment.get("decision") == "merge" and alignment.get("applied"):
            changes.append({"change_id": f"alignment:{alignment['alignment_id']}", "entity_kind": "alignment", "entity_id": alignment["alignment_id"], "action": "merged", "new_id": alignment.get("canonical_node_id")})
    for conflict in conflicts:
        changes.append({"change_id": f"conflict:{conflict['conflict_id']}", "entity_kind": "conflict", "entity_id": conflict["conflict_id"], "action": "conflict_retained", "new_id": None})
    return changes, redirects


def write_progress(output: Path, case_path: Path | None, corpus: dict, message: str):
    output.mkdir(parents=True, exist_ok=True)
    try:
        case = load_json(case_path) if case_path else {}
    except Exception:
        case = {}
    diagnostics = corpus.get("warnings", [])
    errors = [item for item in diagnostics if item.get("severity") == "error"]
    graph = {"schema_version": "1.1", "case_id": case.get("case_id", "unknown"), "status": "unable_to_judge", "nodes": [], "edges": [], "sources": corpus.get("sources", [])}
    result = {
        "case_id": graph["case_id"], "status": "unable_to_judge",
        "run_status": "failed" if errors else "in_progress", "graph": graph, "queries": [],
        "sources": graph["sources"],
        "uncertainties": [{"kind": "input_diagnostic", "statement": item["message"], "manual_handoff": "inspect"} for item in diagnostics],
        "alignment_decisions": [], "alignment_candidates": [], "conflicts": [], "changes": [], "id_redirects": {},
        "artifacts": {}, "validation": {"errors": errors, "missing_contract_fields": [], "progress": message},
    }
    required = contract_fields(case)
    result["validation"]["missing_contract_fields"] = [field for field in required if not contract_field_present(result, field)]
    dump_json(output / "graph.json", graph)
    dump_json(output / "query-results.json", {"case_id": graph["case_id"], "queries": []})
    dump_json(output / "result.json", result)
    dump_json(output / "validation-report.json", {"status": "unable_to_judge", "run_status": result["run_status"], "errors": errors, "warnings": [item for item in diagnostics if item.get("severity") != "error"], "manual_handoff": "inspect", "progress": message})


def write_failure(output: Path, case_path: Path | None, message: str, stage: str):
    output.mkdir(parents=True, exist_ok=True)
    try:
        case = load_json(case_path) if case_path else {}
    except Exception:
        case = {}
    graph_path = output / "graph.json"
    stale_artifacts = graph_path.exists()
    try:
        graph = load_json(graph_path) if graph_path.exists() else {"nodes": [], "edges": []}
        if not isinstance(graph, dict) or not isinstance(graph.get("nodes", []), list):
            raise ValueError("Existing graph has invalid structure")
    except Exception as exc:
        graph = {"nodes": [], "edges": []}
        message = f"{message}; existing graph was unreadable and was not trusted: {exc}"
    required = contract_fields(case)
    error = issue("runtime_failure", message, stage)
    result = {
        "case_id": case.get("case_id", "unknown"),
        "status": "partial" if graph.get("nodes") else "unable_to_judge",
        "run_status": "failed",
        "artifacts_may_be_stale": stale_artifacts,
        "graph": graph,
        "queries": [],
        "sources": graph.get("sources", []),
        "uncertainties": [{"kind": "runtime_failure", "statement": message, "manual_handoff": stage}],
        "alignment_decisions": [], "conflicts": [], "changes": [],
        "validation": {"errors": [error], "missing_contract_fields": []},
    }
    result["validation"]["missing_contract_fields"] = [field for field in required if not contract_field_present(result, field)]
    dump_json(output / "result.json", result)
    dump_json(output / "validation-report.json", {"status": result["status"], "run_status": "failed", "errors": [error], "warnings": [], "manual_handoff": stage})


def build_graph(corpus_path: Path, extraction_path: Path, output: Path, case_path: Path | None, strict: bool = False, queries_path: Path | None = None, overrides_path: Path | None = None, previous_path: Path | None = None) -> dict:
    started = time.perf_counter()
    output.mkdir(parents=True, exist_ok=True)
    corpus = load_json(corpus_path)
    extraction = load_json(extraction_path)
    previous = load_json(previous_path) if previous_path else None
    preferred_ids = {node["node_id"] for node in previous.get("nodes", [])} if previous else set()
    extraction = combine_with_previous(extraction, previous)
    case = load_json(case_path) if case_path else {}
    sources, paragraphs = evidence_lookup(corpus)
    diagnostics = corpus.get("warnings", [])
    errors = [item for item in diagnostics if item.get("severity") == "error"]
    warnings = [item for item in diagnostics if item.get("severity") != "error"]
    nodes, node_ids = [], set()
    for raw in extraction.get("nodes", []):
        node_id = str(raw.get("node_id", ""))
        if not node_id or node_id in node_ids or not re.fullmatch(r"[A-Za-z0-9_.:-]+", node_id):
            errors.append(issue("duplicate_or_invalid_node_id", "Node ID must be unique and contain only letters, digits, _, ., :, or -", node_id))
            continue
        if not isinstance(raw.get("name"), str) or not norm(raw.get("name")) or not isinstance(raw.get("entity_type"), str) or not norm(raw.get("entity_type")):
            errors.append(issue("invalid_node_identity", "Node name and entity_type must be non-empty strings", node_id))
            continue
        if raw.get("scope") not in {"generic_concept", "study_specific", "instance"}:
            errors.append(issue("invalid_scope", "Scope must be generic_concept, study_specific, or instance", node_id))
            continue
        evidence, problems = validate_evidence(raw.get("evidence"), sources, paragraphs, node_id)
        errors.extend(problems)
        if not evidence:
            continue
        node = dict(raw)
        node["evidence"] = evidence
        node["aliases"] = sorted(set(raw.get("aliases", [])))
        nodes.append(node)
        node_ids.add(node_id)
    edges, edge_ids = [], set()
    for raw in extraction.get("edges", []):
        edge_id = str(raw.get("edge_id", ""))
        if not edge_id or edge_id in edge_ids:
            errors.append(issue("duplicate_or_empty_edge_id", "Edge ID must be non-empty and unique", edge_id))
            continue
        if raw.get("subject_id") not in node_ids or raw.get("object_id") not in node_ids:
            errors.append(issue("invalid_endpoint", "Both endpoints must identify evidence-valid nodes", edge_id))
            continue
        if raw.get("predicate") not in PREDICATES:
            errors.append(issue("unknown_predicate", f"Predicate must be one of {sorted(PREDICATES)}", edge_id))
            continue
        if raw.get("polarity") not in {"positive", "negative"}:
            errors.append(issue("missing_polarity", "Every edge must explicitly declare positive or negative polarity", edge_id))
            continue
        if raw.get("claim_status") not in {"own_result", "reported_by_others", "hypothesis"}:
            errors.append(issue("invalid_claim_status", "Claim status must distinguish own_result, reported_by_others, and hypothesis", edge_id))
            continue
        if raw.get("evidence_strength") not in {"direct", "indirect", "inferred"}:
            errors.append(issue("invalid_evidence_strength", "Evidence strength must be direct, indirect, or inferred", edge_id))
            continue
        if not isinstance(raw.get("qualifiers", {}), dict):
            errors.append(issue("invalid_qualifiers", "Qualifiers must be an object; keep values and conditions source-specific", edge_id))
            continue
        evidence, problems = validate_evidence(raw.get("evidence"), sources, paragraphs, edge_id)
        errors.extend(problems)
        if not evidence:
            continue
        negated = negated_relation_evidence(raw.get("predicate"), evidence)
        if raw.get("predicate") == "outperforms" and raw.get("polarity") == "positive" and negated:
            errors.append(issue("negation_mismatch", "A negated outperform statement cannot be encoded as positive polarity; use negative or provide separate disambiguating evidence", edge_id))
            continue
        if raw.get("predicate") in {"supports", "contradicts"} and raw.get("polarity") == "positive" and negated:
            warnings.append(issue("possible_negation_mismatch", "A positive supports/contradicts edge has negation near its predicate; Agent must reread the full sentence and confirm polarity", edge_id, "warning"))
        warnings.extend(numeric_qualifier_warnings(edge_id, raw.get("qualifiers", {}), evidence, paragraphs))
        edge = dict(raw)
        edge["evidence"] = evidence
        edges.append(edge)
        edge_ids.add(edge_id)
    nodes, edges, alignments, candidates, alignment_errors = apply_alignments(
        nodes, edges, extraction.get("alignments", []), sources, paragraphs, preferred_ids
    )
    if previous:
        historical = previous.get("alignment_decisions", [])
        new_ids = {record.get("alignment_id") for record in alignments}
        alignments = [record for record in historical if record.get("alignment_id") not in new_ids] + alignments
        candidates_by_id = {item["candidate_id"]: item for item in previous.get("alignment_candidates", [])}
        candidates_by_id.update({item["candidate_id"]: item for item in candidates})
        candidates = list(candidates_by_id.values())
    candidates = canonicalize_candidates(candidates, alignments, nodes)
    errors.extend(alignment_errors)
    uncertainties, conflicts, auxiliary_errors = validate_auxiliary(extraction, sources, paragraphs, edge_ids)
    errors.extend(auxiliary_errors)
    edge_by_id = {edge["edge_id"]: edge for edge in edges}
    for conflict in conflicts:
        conflict["evidence"] = query_evidence([], [edge_by_id[edge_id] for edge_id in conflict["edge_ids"] if edge_id in edge_by_id])
    node_evidence_sources = {item["source_id"] for node in nodes for item in node.get("evidence", [])}
    edge_evidence_sources = {item["source_id"] for edge in edges for item in edge.get("evidence", [])}
    for source_id in sorted(sources):
        if source_id not in node_evidence_sources or source_id not in edge_evidence_sources:
            errors.append(issue("source_content_missing", "Each independent paper must contribute both node and edge evidence", source_id))
    query_results = []
    if queries_path:
        task_text = None
        if case_path:
            task_path = case_path.parent / "task.md"
            try:
                task_text = task_path.read_text(encoding="utf-8-sig")
            except OSError as exc:
                errors.append(issue("task_missing", str(exc), str(task_path)))
        query_results, query_errors = execute_queries({"nodes": nodes, "edges": edges}, load_json(queries_path), task_text)
        errors.extend(query_errors)
        dump_json(output / "query-results.json", {"case_id": case.get("case_id", extraction.get("case_id", "unknown")), "queries": query_results})
    else:
        errors.append(issue("queries_not_supplied", "Provide at least three executable query specifications", severity="error"))
    changes, id_redirects = compute_changes(previous, nodes, edges, alignments, conflicts)
    status = "partial" if nodes else "unable_to_judge"
    graph = {
        "schema_version": "1.0",
        "case_id": case.get("case_id", extraction.get("case_id", "unknown")),
        "status": status,
        "run_status": "built_pending_quality_gate" if not errors else "build_errors",
        "generated_at": now(),
        "nodes": nodes,
        "edges": edges,
        "sources": corpus.get("sources", []),
        "alignment_decisions": alignments,
        "alignment_candidates": candidates,
        "uncertainties": uncertainties,
        "conflicts": conflicts,
        "changes": changes,
        "id_redirects": id_redirects,
        "incremental_update": bool(previous),
        "alignment_status": extraction.get("alignment_status") or ("decisions_recorded" if alignments else ("no_cross_paper_candidates" if not candidates else "not_assessed")),
        "uncertainty_status": extraction.get("uncertainty_status") or ("items_recorded" if uncertainties else "not_assessed"),
    }
    dump_json(output / "graph.json", graph)
    (output / "graph.md").write_text(graph_markdown(graph), encoding="utf-8", newline="\n")
    export_graphml(output / "graph.graphml", graph)
    export_csv(output, graph)
    result = {
        "case_id": graph["case_id"], "status": status, "run_status": graph["run_status"], "graph": graph, "queries": query_results,
        "sources": graph["sources"], "uncertainties": uncertainties,
        "alignment_decisions": alignments, "alignment_candidates": candidates,
        "conflicts": conflicts, "changes": changes, "id_redirects": id_redirects,
        "alignment_status": graph["alignment_status"], "uncertainty_status": graph["uncertainty_status"],
        "artifacts": {
            "graph_json": "graph.json", "graph_graphml": "graph.graphml",
            "nodes_csv": "nodes.csv", "edges_csv": "edges.csv", "graph_markdown": "graph.md",
            "query_results": "query-results.json", "validation_report": "validation-report.json",
            "graph_preview_png": "graph-preview.png", "graph_preview_svg": "graph-preview.svg",
            "quality_report": "quality-report.json"
        },
    }
    required = contract_fields(case)
    if overrides_path:
        overrides = load_json(overrides_path)
        if not isinstance(overrides, dict):
            errors.append(issue("invalid_overrides", "Result overrides must be a JSON object"))
        else:
            protected = {"case_id", "status", "run_status", "graph", "queries", "sources", "uncertainties", "uncertainty_status", "alignment_decisions", "alignment_candidates", "alignment_status", "conflicts", "changes", "id_redirects", "artifacts", "validation", "run"}
            for field, value in overrides.items():
                root = field.split(".")[0]
                declared = any(field == required_field or field.startswith(required_field + ".") or required_field.startswith(field + ".") for required_field in required)
                if root in protected:
                    warnings.append(issue("protected_override", "Core graph/query/provenance fields cannot be overridden", field, "warning"))
                elif not declared:
                    warnings.append(issue("undeclared_override", "Override ignored because the field is not in output_contract", field, "warning"))
                else:
                    set_nested_path(result, field, value)
    missing = [field for field in required if field and not contract_field_present(result, field)]
    for field in missing:
        errors.append(issue("missing_contract_field", "Result lacks an original output_contract field", field))
    status = "partial" if nodes else "unable_to_judge"
    graph["status"] = status
    result["status"] = status
    run_metadata = {
        "build_runtime_seconds": round(time.perf_counter() - started, 6),
        "python_version": platform.python_version(),
        "script_sha256": sha256_file(Path(__file__).resolve()),
        "corpus_sha256": sha256_file(corpus_path),
        "extraction_sha256": sha256_file(extraction_path),
        "queries_sha256": sha256_file(queries_path) if queries_path else None,
        "previous_graph_sha256": sha256_file(previous_path) if previous_path else None,
    }
    graph["run"] = run_metadata
    result["run"] = run_metadata
    dump_json(output / "graph.json", graph)
    (output / "graph.md").write_text(graph_markdown(graph), encoding="utf-8", newline="\n")
    result["validation"] = {"error_count": len(errors), "warning_count": len(warnings), "missing_contract_fields": missing}
    dump_json(output / "result.json", result)
    report = {"status": status, "run_status": graph["run_status"], "errors": errors, "warnings": warnings,
              "counts": {"sources": len(sources), "nodes": len(nodes), "edges": len(edges)},
              "missing_contract_fields": missing}
    dump_json(output / "validation-report.json", report)
    print(json.dumps(report["counts"] | {"status": status, "errors": len(errors), "warnings": len(warnings)}, ensure_ascii=False))
    if strict and errors:
        raise SystemExit(2)
    return graph


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect_parser = sub.add_parser("inspect")
    inspect_parser.add_argument("--input", required=True, type=Path)
    inspect_parser.add_argument("--output", required=True, type=Path)
    inspect_parser.add_argument("--result-output", type=Path)
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--corpus", required=True, type=Path)
    build_parser.add_argument("--extraction", required=True, type=Path)
    build_parser.add_argument("--output", required=True, type=Path)
    build_parser.add_argument("--case", type=Path)
    build_parser.add_argument("--queries", type=Path)
    build_parser.add_argument("--overrides", type=Path)
    build_parser.add_argument("--previous-graph", type=Path)
    build_parser.add_argument("--strict", action="store_true")
    query_parser = sub.add_parser("query")
    query_parser.add_argument("--graph", required=True, type=Path)
    query_parser.add_argument("--queries", required=True, type=Path)
    query_parser.add_argument("--task", required=True, type=Path)
    query_parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "inspect":
            index = inspect_corpus(args.input, args.output)
            if args.result_output:
                write_progress(args.result_output, args.input / "case.json", index, "Corpus inspection completed; scientific extraction is pending")
            error_count = sum(item.get("severity") == "error" for item in index["warnings"])
            print(json.dumps({"sources": len(index["sources"]), "paragraphs": len(index["paragraphs"]), "skipped_paragraphs": index["skipped_paragraph_count"], "warnings": len(index["warnings"]) - error_count, "errors": error_count, "progress_result_written": bool(args.result_output)}, ensure_ascii=False))
            if error_count:
                raise SystemExit(2)
        elif args.command == "build":
            build_graph(args.corpus, args.extraction, args.output, args.case, args.strict, args.queries, args.overrides, args.previous_graph)
        else:
            graph = load_json(args.graph)
            results, query_errors = execute_queries(graph, load_json(args.queries), args.task.read_text(encoding="utf-8-sig"))
            payload = {"case_id": graph.get("case_id", "unknown"), "queries": results, "errors": query_errors}
            dump_json(args.output, payload)
            print(json.dumps({"queries": len(results), "errors": len(query_errors), "statuses": [item["status"] for item in results]}, ensure_ascii=False))
            if query_errors:
                raise SystemExit(2)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as exc:
        failure_output = None
        if args.command == "build":
            failure_output = args.output
        elif args.command == "inspect":
            failure_output = args.result_output
        elif args.command == "query":
            failure_output = args.output.parent
        if failure_output:
            write_failure(failure_output, getattr(args, "case", None), str(exc), args.command)
        print(json.dumps({"status": "failed", "error": str(exc), "partial_result_written": bool(failure_output)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
