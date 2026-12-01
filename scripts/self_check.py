#!/usr/bin/env python3
"""Mechanical quality gate and final status synchronizer for evidence-graph runs."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from xml.etree import ElementTree as ET

ALLOWED_CLAIMS = {"own_result", "reported_by_others", "hypothesis"}
ALLOWED_STRENGTH = {"direct", "indirect", "inferred"}
ALLOWED_POLARITY = {"positive", "negative"}
REQUIRED_ARTIFACTS = [
    "graph.json", "graph.graphml", "nodes.csv", "edges.csv", "graph.md",
    "query-results.json", "result.json", "validation-report.json",
    "graph-preview.png", "graph-preview.svg",
]
OPTIONAL_EMPTY = {"uncertainties", "conflicts", "alignment_decisions", "alignment_candidates", "id_redirects"}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def canonical_fingerprint(output: Path) -> str:
    graph = read_json(output / "graph.json")
    queries = read_json(output / "query-results.json").get("queries", [])
    payload = {
        "nodes": sorted(graph.get("nodes", []), key=lambda item: item["node_id"]),
        "edges": sorted(graph.get("edges", []), key=lambda item: item["edge_id"]),
        "alignments": sorted(graph.get("alignment_decisions", []), key=lambda item: item.get("alignment_id", "")),
        "uncertainties": sorted(graph.get("uncertainties", []), key=lambda item: item.get("uncertainty_id", "")),
        "conflicts": sorted(graph.get("conflicts", []), key=lambda item: item.get("conflict_id", "")),
        "queries": sorted(queries, key=lambda item: item["query_id"]),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def required_fields(case: dict) -> list[str]:
    contract = case.get("output_contract", {})
    if isinstance(contract, list):
        return [str(item.get("name", item.get("path", ""))) if isinstance(item, dict) else str(item) for item in contract]
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("properties"), dict):
        fields = list(contract["properties"])
        required = contract.get("required", [])
        if isinstance(required, list):
            for item in required:
                if item not in fields:
                    fields.append(item)
        return fields
    for key in ("required_fields", "required", "fields"):
        value = contract.get(key)
        if isinstance(value, list):
            return [str(item.get("name", item.get("path", ""))) if isinstance(item, dict) else str(item) for item in value]
        if isinstance(value, dict):
            return list(value)
    reserved = {"type", "title", "description", "additionalProperties", "$schema"}
    return [key for key, value in contract.items() if key not in reserved and isinstance(value, (str, dict))]


def nested_present(value: dict, path: str) -> bool:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    if current is None or (isinstance(current, str) and not current.strip()):
        return False
    if isinstance(current, (list, dict)) and not current and path.split(".")[-1] not in OPTIONAL_EMPTY:
        return False
    return True


def normalized_text(value) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def normalized_doi(value) -> str:
    text = normalized_text(value).casefold()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return re.sub(r"^doi:\s*", "", text)


def finalize_outputs(output: Path, passed: bool, failure_ids: list[str]) -> None:
    """Synchronize final status without concealing a failed quality gate."""
    graph_path, result_path = output / "graph.json", output / "result.json"
    if not graph_path.exists() or not result_path.exists():
        return
    try:
        graph, result = read_json(graph_path), read_json(result_path)
        validation = read_json(output / "validation-report.json") if (output / "validation-report.json").exists() else {}
        validation["errors"] = [item for item in validation.get("errors", []) if item.get("code") != "quality_gate_failed"]
        queries = read_json(output / "query-results.json").get("queries", []) if (output / "query-results.json").exists() else []
        status = "success" if passed else ("partial" if graph.get("nodes") else "unable_to_judge")
        run_status = "completed" if passed else "quality_gate_failed"
        graph["status"], graph["run_status"] = status, run_status
        result["status"], result["run_status"] = status, run_status
        result["graph"] = graph
        result["queries"] = queries
        result.setdefault("validation", {})["quality_gate_passed"] = passed
        result["validation"]["quality_gate_failures"] = failure_ids
        validation["status"], validation["run_status"] = status, run_status
        validation["quality_gate_passed"] = passed
        validation["quality_gate_failures"] = failure_ids
        if not passed:
            validation.setdefault("errors", []).append({"code": "quality_gate_failed", "message": "Final quality gate failed", "item_id": ";".join(failure_ids), "severity": "error"})
        result["validation"]["error_count"] = len(validation.get("errors", []))
        result["validation"]["warning_count"] = len(validation.get("warnings", []))
        write_json(graph_path, graph)
        write_json(result_path, result)
        write_json(output / "validation-report.json", validation)
        markdown_path = output / "graph.md"
        if markdown_path.exists():
            text = markdown_path.read_text(encoding="utf-8")
            text = re.sub(r"Status: \*\*.*?\*\*", f"Status: **{status}**", text, count=1)
            markdown_path.write_text(text, encoding="utf-8", newline="\n")
    except Exception:
        raise


def check_run(output: Path, case_path: Path, repeats: list[Path], skill_root: Path | None = None) -> dict:
    checks = []

    def add(check_id: str, passed: bool | None, details: str):
        checks.append({"check_id": check_id, "passed": passed, "details": details})

    for filename in REQUIRED_ARTIFACTS:
        path = output / filename
        add(f"artifact:{filename}", path.is_file() and path.stat().st_size > 0, "exists and non-empty")
    required_reads = ["graph.json", "result.json", "query-results.json", "validation-report.json"]
    if not all((output / name).exists() for name in required_reads):
        return {"status": "failed", "checks": checks, "passed": False}
    graph = read_json(output / "graph.json")
    result = read_json(output / "result.json")
    query_results = read_json(output / "query-results.json").get("queries", [])
    validation = read_json(output / "validation-report.json")
    case = read_json(case_path)
    add("case_id", result.get("case_id") == case.get("case_id") == graph.get("case_id"), "result, case, and graph IDs agree")
    fields = required_fields(case)
    missing = [field for field in fields if not nested_present(result, field)]
    add("output_contract", not missing, f"missing_or_empty={missing}")
    add("result_graph_consistency", result.get("graph") == graph, "result.graph exactly matches graph.json")
    add("result_query_consistency", result.get("queries") == query_results, "result.queries exactly matches executed query-results.json")
    add("result_provenance_consistency", all(result.get(key) == graph.get(key) for key in ("sources", "uncertainties", "alignment_decisions", "conflicts", "changes")), "core provenance fields match graph.json")
    errors = [item for item in validation.get("errors", []) if item.get("code") != "quality_gate_failed"]
    add("validation_clean", not errors, f"error_count={len(errors)}")
    statuses = {result.get("status"), graph.get("status"), validation.get("status")}
    add("status_consistency", len(statuses) == 1 and statuses <= {"partial", "success"}, f"pre-final statuses={sorted(statuses)}; success is assigned only after this gate")
    source_records = graph.get("sources", [])
    sources = {source["source_id"] for source in source_records}
    add("two_independent_sources", len(sources) == 2, f"source_ids={sorted(sources)}")
    add("source_content_and_license", all(source.get("paragraph_count", 0) > 0 and source.get("sha256") and source.get("license") for source in source_records), "both sources have paragraphs, content hash, and redistribution license")
    node_evidence_sources = {entry.get("source_id") for node in graph.get("nodes", []) for entry in node.get("evidence", [])}
    edge_evidence_sources = {entry.get("source_id") for edge in graph.get("edges", []) for entry in edge.get("evidence", [])}
    add("actual_two_paper_coverage", all(source_id in node_evidence_sources and source_id in edge_evidence_sources for source_id in sources), f"node_sources={sorted(node_evidence_sources)}; edge_sources={sorted(edge_evidence_sources)}")
    nonnull_dois = [normalized_doi(source.get("doi")) for source in source_records if source.get("doi")]
    doi_ok = len(nonnull_dois) == len(set(nonnull_dois)) and (case.get("synthetic") is True or len(nonnull_dois) == 2)
    add("distinct_real_dois", doi_ok, "official papers require two distinct non-null DOIs; synthetic fixture is explicitly exempt")

    evidence_ok = True
    evidence_details = []
    for kind, items in (("node", graph.get("nodes", [])), ("edge", graph.get("edges", []))):
        for item in items:
            item_id = item.get("node_id" if kind == "node" else "edge_id", "unknown")
            evidence = item.get("evidence", [])
            valid = bool(evidence) and all(entry.get("source_id") in sources and entry.get("paragraph_id") and entry.get("quote") and entry.get("quote_verified") is True and entry.get("locator_type") == "source_native_paragraph_id" for entry in evidence)
            if not valid:
                evidence_ok = False
                evidence_details.append(f"{kind}:{item_id}")
    add("all_nodes_edges_traceable", evidence_ok, f"invalid={evidence_details}")
    add("graph_nonempty", bool(graph.get("nodes")) and bool(graph.get("edges")), f"nodes={len(graph.get('nodes', []))}, edges={len(graph.get('edges', []))}")
    node_ids = [node["node_id"] for node in graph.get("nodes", [])]
    edge_ids = [edge["edge_id"] for edge in graph.get("edges", [])]
    add("unique_ids", len(node_ids) == len(set(node_ids)) and len(edge_ids) == len(set(edge_ids)), "canonical node and edge IDs are unique")
    add("edge_endpoints", all(edge.get("subject_id") in node_ids and edge.get("object_id") in node_ids for edge in graph.get("edges", [])), "all endpoints exist")
    semantic_warnings = [item for item in validation.get("warnings", []) if item.get("code") in {"numeric_qualifier_not_near_quote", "possible_negation_mismatch"}]
    add("edge_semantics", all(edge.get("claim_status") in ALLOWED_CLAIMS and edge.get("evidence_strength") in ALLOWED_STRENGTH and edge.get("polarity") in ALLOWED_POLARITY and isinstance(edge.get("qualifiers"), dict) for edge in graph.get("edges", [])), f"claim, strength, polarity, and qualifiers are explicit; manual_semantic_warnings={len(semantic_warnings)}")
    add("member_id_coverage", all(node.get("member_node_ids") and node.get("source_ids") for node in graph.get("nodes", [])), "member IDs and source IDs retained")

    alignments = graph.get("alignment_decisions", [])
    candidates = graph.get("alignment_candidates", [])
    unresolved_candidates = [item.get("candidate_id") for item in candidates if item.get("decision") == "needs_review"]
    add("alignment_candidates_adjudicated", not unresolved_candidates, f"needs_review={unresolved_candidates}")
    alignment_ok = bool(alignments) or graph.get("alignment_status") == "no_cross_paper_candidates"
    add("alignment_accounting", alignment_ok, "decisions exist, or an explicit no-candidate status is provided")
    member_to_canonical = {member: node["node_id"] for node in graph.get("nodes", []) for member in node.get("member_node_ids", [node["node_id"]])}
    violated_constraints = []
    unsafe_merges = []
    node_by_id = {node["node_id"]: node for node in graph.get("nodes", [])}
    for alignment in alignments:
        left = member_to_canonical.get(alignment.get("left_node_id"), alignment.get("left_node_id"))
        right = member_to_canonical.get(alignment.get("right_node_id"), alignment.get("right_node_id"))
        if alignment.get("decision") in {"distinct", "uncertain"} and left == right:
            violated_constraints.append(alignment.get("alignment_id"))
        if alignment.get("decision") == "merge" and alignment.get("applied"):
            canonical = node_by_id.get(alignment.get("canonical_node_id"))
            if not canonical or canonical.get("scope") != "generic_concept":
                unsafe_merges.append(alignment.get("alignment_id"))
    add("transitive_nonmerge_constraints", not violated_constraints, f"violated={violated_constraints}")
    add("no_instance_merge", not unsafe_merges, f"unsafe={unsafe_merges}")
    uncertainty_ok = bool(graph.get("uncertainties")) or graph.get("uncertainty_status") == "none_identified"
    add("uncertainty_accounting", uncertainty_ok, "items exist or uncertainty_status=none_identified is explicit")
    add("change_records", bool(result.get("changes")), "initial or incremental change records exist")

    task_path = case_path.parent / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.exists() else ""
    add("task_file", bool(task_text.strip()), f"task_path={task_path}")
    valid_queries = [query for query in query_results if query.get("executed") is True and query.get("status") in {"answered", "unresolved", "no_result"}]
    add("query_count", len(valid_queries) >= 3, f"valid_executed_queries={len(valid_queries)}")
    task_mappings = [normalized_text(query.get("task_requirement", "")) for query in valid_queries]
    task_quotes = [normalized_text(query.get("task_quote", "")) for query in valid_queries]
    normalized_task = normalized_text(task_text)
    mapping_ok = all(task_mappings) and len(task_mappings) == len(set(task_mappings)) and all(len(quote) >= 4 and quote in normalized_task for quote in task_quotes) and len(task_quotes) == len(set(task_quotes))
    add("query_task_mapping", mapping_ok, "each query has distinct task_requirement and an exact, distinct task_quote substring from task.md")
    add("query_nonempty_coverage", any(query.get("status") in {"answered", "unresolved"} for query in valid_queries), "at least one mapped query returns an evidence-bearing subgraph")
    query_ok = True
    for query in query_results:
        subgraph = query.get("subgraph", {})
        has_match = bool(subgraph.get("nodes") or subgraph.get("edges"))
        valid = query.get("executed") is True and query.get("status") in {"answered", "unresolved", "no_result"} and "evidence" in query and "unresolved" in query
        if query.get("status") in {"answered", "unresolved"}:
            valid = valid and has_match and bool(query.get("evidence"))
        if query.get("status") == "no_result":
            valid = valid and not has_match and bool(query.get("unresolved"))
        query_ok = query_ok and valid
    add("query_evidence_and_boundaries", query_ok, "each query has an executed status, subgraph, evidence, and unresolved boundaries")
    try:
        graphml_root = ET.parse(output / "graph.graphml").getroot()
        xml_node_ids = {element.get("id") for element in graphml_root.findall(".//{*}node")}
        xml_edge_ids = {element.get("id") for element in graphml_root.findall(".//{*}edge")}
        graphml_ok = xml_node_ids == set(node_ids) and xml_edge_ids == set(edge_ids)
    except Exception:
        graphml_ok = False
    add("graphml_parseable", graphml_ok, "GraphML XML parses and node/edge IDs exactly match graph.json")
    png_ok = (output / "graph-preview.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n") if (output / "graph-preview.png").exists() else False
    try:
        ET.parse(output / "graph-preview.svg")
        svg_ok = True
    except Exception:
        svg_ok = False
    add("real_previews", png_ok and svg_ok, "PNG signature and editable SVG XML verified")
    with open(output / "nodes.csv", encoding="utf-8-sig", newline="") as handle:
        node_csv_rows = list(csv.DictReader(handle))
    with open(output / "edges.csv", encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    add("csv_id_roundtrip", {row.get("node_id") for row in node_csv_rows} == set(node_ids) and {row.get("edge_id") for row in csv_rows} == set(edge_ids), "CSV node/edge IDs exactly match graph.json")
    graph_edge_polarity = {edge["edge_id"]: edge["polarity"] for edge in graph.get("edges", [])}
    add("csv_polarity_roundtrip", bool(csv_rows) and all(row.get("polarity") == graph_edge_polarity.get(row.get("edge_id")) for row in csv_rows), "edge CSV preserves positive/negative polarity")
    markdown = (output / "graph.md").read_text(encoding="utf-8")
    add("markdown_polarity", all(f"`{edge['polarity']}`" in markdown for edge in graph.get("edges", [])), "Markdown includes each edge polarity")

    fingerprint = canonical_fingerprint(output)
    if repeats:
        repeat_fingerprints = {str(path): canonical_fingerprint(path) for path in repeats}
        add("repeat_semantic_stability", all(value == fingerprint for value in repeat_fingerprints.values()), f"sha256={fingerprint}; repeats={repeat_fingerprints}")
    else:
        add("repeat_semantic_stability", None, f"not_run; current sha256={fingerprint}")

    skill_root = Path(skill_root) if skill_root is not None else Path(__file__).resolve().parent.parent
    resources = None
    try:
        if not skill_root.is_dir():
            raise FileNotFoundError(f"skill_root not found or not a directory: {skill_root}")
        resources = [path for path in skill_root.rglob("*") if path.is_file()]
        total_bytes = sum(path.stat().st_size for path in resources)
        add("resource_count", len(resources) <= 50, f"files={len(resources)}; skill_root={skill_root}")
        add("resource_sizes", all(path.stat().st_size <= 500_000 for path in resources) and total_bytes <= 2_000_000, f"total_bytes={total_bytes}")
        add("no_symlinks", not any(path.is_symlink() for path in skill_root.rglob("*")), "submission contains no symlinks")
    except OSError as exc:
        for check_id in ("resource_count", "resource_sizes", "no_symlinks"):
            add(check_id, None, f"not_run; {exc}")
    if resources is None:
        add("utf8_text_resources", None, "not_run; skill_root is unavailable or unreadable")
    else:
        try:
            for path in resources:
                path.read_text(encoding="utf-8")
            utf8_ok = True
        except UnicodeDecodeError:
            utf8_ok = False
        except OSError:
            utf8_ok = None
        add("utf8_text_resources", utf8_ok, "all bundled resources decode as UTF-8 text" if utf8_ok is not None else "not_run; resource read failure")
    skill_path = skill_root / "SKILL.md"
    if not skill_path.is_file():
        add("skill_frontmatter", None, "not_run; SKILL.md not found under skill_root")
    else:
        try:
            skill_text = skill_path.read_text(encoding="utf-8")
            frontmatter = re.match(r"^---\n(.*?)\n---\n", skill_text, flags=re.DOTALL)
            frontmatter_ok = bool(frontmatter and re.search(r"^name:\s*\S+", frontmatter.group(1), re.MULTILINE) and re.search(r"^description:\s*\S+", frontmatter.group(1), re.MULTILINE))
            add("skill_frontmatter", frontmatter_ok, "name and description frontmatter present")
        except OSError as exc:
            add("skill_frontmatter", None, f"not_run; SKILL.md could not be read: {exc}")
    passed = all(check["passed"] is not False for check in checks)
    return {"status": "passed" if passed else "failed", "passed": passed, "semantic_sha256": fingerprint, "warnings": validation.get("warnings", []), "checks": checks}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--repeat", nargs="*", type=Path, default=[])
    parser.add_argument("--skill-root", type=Path, default=None, help="Skill resource root; defaults to the script's parent directory's parent")
    args = parser.parse_args()
    try:
        report = check_run(args.output, args.case, args.repeat, args.skill_root)
    except Exception as exc:
        report = {"status": "failed", "passed": False, "checks": [{"check_id": "quality_gate_runtime", "passed": False, "details": str(exc)}]}
    failures = [check["check_id"] for check in report["checks"] if check["passed"] is False]
    try:
        finalize_outputs(args.output, report["passed"], failures)
    except Exception as exc:
        report["passed"] = False
        report["status"] = "failed"
        report["checks"].append({"check_id": "finalization_runtime", "passed": False, "details": str(exc)})
        failures = [check["check_id"] for check in report["checks"] if check["passed"] is False]
    report["final_status"] = "success" if report["passed"] else "partial_or_unable"
    write_json(args.output / "quality-report.json", report)
    skipped = [check["check_id"] for check in report["checks"] if check["passed"] is None]
    print(json.dumps({"status": report["status"], "checks": len(report["checks"]), "failures": failures, "not_run": skipped, "warnings": len(report.get("warnings", [])), "semantic_sha256": report.get("semantic_sha256")}, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
