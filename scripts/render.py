#!/usr/bin/env python3
"""Render a deterministic, editable SVG and real PNG preview of graph.json."""
from __future__ import annotations

import argparse
import json
import textwrap
from collections import defaultdict
from pathlib import Path


def render(graph_path: Path, prefix: Path, max_nodes: int = 40) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch
    from matplotlib.lines import Line2D

    graph = json.loads(graph_path.read_text(encoding="utf-8-sig"))
    all_nodes = sorted(graph.get("nodes", []), key=lambda item: item["node_id"])
    all_edges = sorted(graph.get("edges", []), key=lambda item: item["edge_id"])
    if not all_nodes:
        raise ValueError("Cannot render an evidence graph with zero nodes")
    degree = defaultdict(int)
    for edge in all_edges:
        degree[edge["subject_id"]] += 1
        degree[edge["object_id"]] += 1
    selected = sorted(all_nodes, key=lambda node: (-degree[node["node_id"]], node["node_id"]))[:max_nodes]
    selected_ids = {node["node_id"] for node in selected}
    edges = [edge for edge in all_edges if edge["subject_id"] in selected_ids and edge["object_id"] in selected_ids]
    lane_by_type = {
        "researcher": "researcher",
        "material": "material / sample", "material_instance": "material / sample",
        "method": "method / model", "model_instance": "method / model",
        "dataset": "dataset",
        "task": "task / metric / conclusion", "metric": "task / metric / conclusion", "conclusion": "task / metric / conclusion",
    }
    grouped = defaultdict(list)
    for node in selected:
        grouped[lane_by_type.get(node["entity_type"], "other")].append(node)
    lane_order = ["researcher", "material / sample", "method / model", "dataset", "task / metric / conclusion", "other"]
    columns = [lane for lane in lane_order if lane in grouped]
    positions = {}
    for column_index, lane in enumerate(columns):
        rows = sorted(grouped[lane], key=lambda node: (node["entity_type"], node["node_id"]))
        max_rows = max(len(grouped[kind]) for kind in columns)
        for row_index, node in enumerate(rows):
            y = max_rows - row_index - 1 + (max_rows - len(rows)) / 2
            positions[node["node_id"]] = (column_index * 4.3, y * 2.15)
    width = max(13, len(columns) * 4.3)
    height = max(8, max(len(grouped[kind]) for kind in columns) * 2.15 + 2)
    figure, axis = plt.subplots(figsize=(width, height))
    axis.set_axis_off()
    scope_colors = {"generic_concept": "#d9edf7", "study_specific": "#fff2cc", "instance": "#eadcf8"}
    for index, edge in enumerate(edges):
        start, end = positions[edge["subject_id"]], positions[edge["object_id"]]
        negative = edge.get("polarity") == "negative"
        indirect = edge.get("evidence_strength") != "direct" or edge.get("claim_status") != "own_result"
        color = "#c43d3d" if negative else ("#7f7f7f" if indirect else "#35566b")
        arrow = FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=12,
                                connectionstyle=f"arc3,rad={0.08 if index % 2 else -0.08}",
                                linewidth=1.0, linestyle="--" if indirect else "-",
                                color=color, alpha=0.72, shrinkA=24, shrinkB=24, zorder=1)
        axis.add_patch(arrow)
        label_x, label_y = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
        polarity = "−" if negative else "+"
        axis.text(label_x, label_y + 0.12, f"{edge['predicate']} {polarity}", fontsize=6.5,
                  color=color, ha="center", va="center", zorder=1,
                  bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.8, "pad": 0.5})
    for node in selected:
        x, y = positions[node["node_id"]]
        box = FancyBboxPatch((x - 1.35, y - 0.55), 2.7, 1.1,
                             boxstyle="round,pad=0.08,rounding_size=0.12",
                             linewidth=1.0, edgecolor="#4a5a66",
                             facecolor=scope_colors.get(node["scope"], "#e7ecef"), zorder=2)
        axis.add_patch(box)
        label = "\n".join(textwrap.wrap(node["name"], width=24, max_lines=2, placeholder="…"))
        axis.text(x, y + 0.12, label, ha="center", va="center", fontsize=8, color="#16232d", zorder=3)
        source_count = len({item["source_id"] for item in node.get("evidence", [])})
        axis.text(x, y - 0.35, f"{node['node_id']} · {source_count} source(s)", ha="center", va="center", fontsize=5.5, color="#52616b", zorder=3)
    for column_index, lane in enumerate(columns):
        x_positions = [positions[node["node_id"]][0] for node in grouped[lane]]
        axis.text(sum(x_positions) / len(x_positions), -1.25, lane, ha="center", fontsize=9, weight="bold", color="#33444f")
    title = f"Evidence graph · {graph.get('case_id', 'unknown')} · {len(all_nodes)} nodes / {len(all_edges)} edges"
    if len(selected) < len(all_nodes):
        title += f" · preview shows {len(selected)} highest-degree nodes"
    axis.set_title(title, fontsize=13, pad=18)
    axis.legend(handles=[
        Patch(facecolor=scope_colors["generic_concept"], edgecolor="#4a5a66", label="generic concept"),
        Patch(facecolor=scope_colors["study_specific"], edgecolor="#4a5a66", label="study specific"),
        Patch(facecolor=scope_colors["instance"], edgecolor="#4a5a66", label="instance"),
        Line2D([0], [0], color="#c43d3d", label="negative polarity"),
        Line2D([0], [0], color="#7f7f7f", linestyle="--", label="indirect / cited / hypothesis"),
    ], loc="upper center", bbox_to_anchor=(0.5, -0.02), ncol=3, frameon=False, fontsize=8)
    axis.autoscale_view()
    axis.margins(0.12)
    figure.tight_layout()
    prefix.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(prefix.with_suffix(".png"), dpi=180, bbox_inches="tight", metadata={"Software": "literature-evidence-graph render.py"})
    figure.savefig(prefix.with_suffix(".svg"), bbox_inches="tight", metadata={"Date": None})
    plt.close(figure)
    print(json.dumps({"nodes_rendered": len(selected), "edges_rendered": len(edges), "png": str(prefix.with_suffix('.png')), "svg": str(prefix.with_suffix('.svg'))}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", required=True, type=Path)
    parser.add_argument("--output-prefix", required=True, type=Path)
    parser.add_argument("--max-nodes", type=int, default=40)
    args = parser.parse_args()
    if args.max_nodes < 1 or args.max_nodes > 200:
        parser.error("--max-nodes must be between 1 and 200")
    try:
        render(args.graph, args.output_prefix, args.max_nodes)
    except Exception as exc:
        output = args.output_prefix.parent
        output.mkdir(parents=True, exist_ok=True)
        failure = {"status": "failed", "stage": "render", "error": str(exc), "manual_handoff": "Install a compatible Matplotlib or inspect graph.json; do not fabricate previews."}
        (output / "render-error.json").write_text(json.dumps(failure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        result_path = output / "result.json"
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8-sig"))
                status = "partial" if result.get("graph", {}).get("nodes") else "unable_to_judge"
                graph_path = output / "graph.json"
                graph = json.loads(graph_path.read_text(encoding="utf-8-sig")) if graph_path.exists() else result.get("graph", {})
                graph["status"], graph["run_status"] = status, "failed"
                result["status"], result["run_status"], result["graph"] = status, "failed", graph
                result.setdefault("validation", {})["render_error"] = str(exc)
                result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
                graph_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
                validation_path = output / "validation-report.json"
                if validation_path.exists():
                    validation = json.loads(validation_path.read_text(encoding="utf-8-sig"))
                    validation["status"], validation["run_status"] = status, "failed"
                    validation.setdefault("errors", []).append({"code": "render_failed", "message": str(exc), "severity": "error"})
                    validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            except Exception:
                pass
        print(json.dumps(failure, ensure_ascii=False))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
