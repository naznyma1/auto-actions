"""Command line interface for the auto actions toolchain."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

from .dependency_graph import DependencyGraph, build_dependency_graph
from .models import ProjectProfile
from .pipeline_generator import generate_workflow, write_workflow
from .repository_scanner import discover_projects


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "scan":
        return _handle_scan(
            Path(args.path),
            args.format,
            Path(args.output) if args.output else None,
            include_subdirectories=not args.no_subdirectories,
            max_depth=args.max_depth,
        )
    if args.command == "generate-ci":
        destination = Path(args.output) if args.output else Path(args.path) / ".github/workflows/auto-actions.yml"
        return _handle_generate_ci(
            Path(args.path),
            destination,
            args.name,
            args.stdout,
            project_selector=args.project,
            include_subdirectories=not args.no_subdirectories,
            max_depth=args.max_depth,
        )
    if args.command == "analyze":
        workflow_path = Path(args.path) / ".github/workflows/auto-actions.yml"
        if args.workflow_output:
            workflow_path = Path(args.workflow_output)
        return _handle_analyze(
            Path(args.path),
            Path(args.graph_output),
            workflow_path,
            args.workflow_name,
            project_selector=args.project,
            include_subdirectories=not args.no_subdirectories,
            max_depth=args.max_depth,
        )

    parser.print_help()
    return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="auto-actions", description="Repository inspector and GitHub Actions generator")
    subparsers = parser.add_subparsers(dest="command")

    scan_parser = subparsers.add_parser("scan", help="Inspect a repository and output dependency metadata")
    scan_parser.add_argument("--path", default=".", help="Repository root path")
    scan_parser.add_argument("--format", choices=("json", "mermaid", "text"), default="json", help="Output format")
    scan_parser.add_argument("--output", help="Optional file to store the results")
    scan_parser.add_argument("--max-depth", type=int, default=2, help="Maximum depth for scanning subdirectories")
    scan_parser.add_argument(
        "--no-subdirectories",
        action="store_true",
        help="Limit discovery to the repository root (no subdirectories)",
    )

    workflow_parser = subparsers.add_parser("generate-ci", help="Produce a GitHub Actions workflow for the repository")
    workflow_parser.add_argument("--path", default=".", help="Repository root path")
    workflow_parser.add_argument("--output", help="Write workflow to the provided file path")
    workflow_parser.add_argument("--name", default="Auto Actions CI", help="Workflow display name")
    workflow_parser.add_argument("--stdout", action="store_true", help="Print workflow instead of writing to disk")
    workflow_parser.add_argument(
        "--project",
        help="Relative path to the project root or manifest when multiple projects are present",
    )
    workflow_parser.add_argument("--max-depth", type=int, default=2, help="Search depth for project manifests")
    workflow_parser.add_argument(
        "--no-subdirectories",
        action="store_true",
        help="Limit manifest discovery to the repository root",
    )

    analyze_parser = subparsers.add_parser("analyze", help="Generate dependency graph and CI workflow in one step")
    analyze_parser.add_argument("--path", default=".", help="Repository root path")
    analyze_parser.add_argument("--graph-output", default="dependency-graph.json", help="File to write dependency graph metadata")
    analyze_parser.add_argument("--workflow-output", help="Override the default workflow destination")
    analyze_parser.add_argument("--workflow-name", default="Auto Actions CI", help="Workflow display name")
    analyze_parser.add_argument(
        "--project",
        help="Relative path to the project root or manifest to target when multiple projects are present",
    )
    analyze_parser.add_argument("--max-depth", type=int, default=2, help="Search depth for project manifests")
    analyze_parser.add_argument(
        "--no-subdirectories",
        action="store_true",
        help="Limit manifest discovery to the repository root",
    )

    return parser


def _handle_scan(
    root: Path,
    output_format: str,
    destination: Optional[Path],
    *,
    include_subdirectories: bool,
    max_depth: int,
) -> int:
    profiles = discover_projects(root, include_subdirectories=include_subdirectories, max_depth=max_depth)
    if not profiles:
        print(f"No supported project detected in {root}", file=sys.stderr)
        return 2

    graphs = [build_dependency_graph(profile) for profile in profiles]

    if output_format == "json":
        payload = json.dumps([graph.to_dict() for graph in graphs], indent=2)
    elif output_format == "mermaid":
        payload = "\n\n".join(_mermaid_block(graph) for graph in graphs)
    else:
        payload = "\n\n".join(_format_text_summary(graph) for graph in graphs)

    if destination:
        destination.write_text(payload)
    else:
        print(payload)
    return 0


def _handle_generate_ci(
    root: Path,
    destination: Path,
    workflow_name: str,
    to_stdout: bool,
    *,
    project_selector: Optional[str],
    include_subdirectories: bool,
    max_depth: int,
) -> int:
    profiles = discover_projects(root, include_subdirectories=include_subdirectories, max_depth=max_depth)
    if not profiles:
        print(f"No supported project detected in {root}", file=sys.stderr)
        return 2

    try:
        profile = _select_profile(root, profiles, project_selector)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    workflow = generate_workflow(profile, workflow_name)
    if to_stdout:
        print(workflow)
    else:
        write_workflow(profile, destination, workflow_name)
        print(f"Workflow written to {destination} (project: {profile.root})")
    return 0


def _handle_analyze(
    root: Path,
    graph_output: Path,
    workflow_destination: Path,
    workflow_name: str,
    *,
    project_selector: Optional[str],
    include_subdirectories: bool,
    max_depth: int,
) -> int:
    profiles = discover_projects(root, include_subdirectories=include_subdirectories, max_depth=max_depth)
    if not profiles:
        print(f"No supported project detected in {root}", file=sys.stderr)
        return 2

    graphs = [build_dependency_graph(profile) for profile in profiles]
    graph_output.write_text(json.dumps([graph.to_dict() for graph in graphs], indent=2))

    try:
        selected = _select_profile(root, profiles, project_selector)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    write_workflow(selected, workflow_destination, workflow_name)
    print(f"Dependency graph saved to {graph_output}")
    print(f"Workflow saved to {workflow_destination} (project: {selected.root})")
    return 0


def _format_text_summary(graph: DependencyGraph) -> str:
    profile = graph.project
    lines = [
        f"Project: {profile.root.name}",
        f"Language: {profile.language}",
        f"Manifest: {profile.manifest_path}",
        f"Direct dependencies: {len(profile.dependencies)}",
    ]

    total_nodes = len(graph.nodes) - (1 if profile.root.name in graph.nodes else 0)
    transitive = max(total_nodes - len(profile.dependencies), 0)
    lines.append(f"Transitive dependencies: {transitive}")

    if profile.test_command:
        lines.append(f"Test command: {profile.test_command}")
    if profile.build_command:
        lines.append(f"Build command: {profile.build_command}")

    lines.append("")
    lines.append("Dependency edges:")
    for source, targets in graph.adjacency.items():
        for target in targets:
            lines.append(f"  - {source} -> {target}")

    risk_summary = _summarise_risk(graph)
    if risk_summary:
        lines.append("")
        lines.append("Risk overview:")
        lines.extend(f"  - {item}" for item in risk_summary)

    return "\n".join(lines)


def _mermaid_block(graph: DependencyGraph) -> str:
    header = f"%% {graph.project.root}"
    return f"{header}\n{graph.to_mermaid()}"


def _summarise_risk(graph: DependencyGraph) -> List[str]:
    buckets: Dict[str, List[str]] = {"high": [], "medium": [], "low": [], "unknown": []}
    for dependency in graph.nodes.values():
        if dependency.name == graph.project.root.name:
            continue
        risk = str(dependency.metadata.get("risk", "unknown")).lower()
        if risk not in buckets:
            risk = "unknown"
        buckets[risk].append(dependency.name)

    summary: List[str] = []
    for level in ("high", "medium", "low", "unknown"):
        if buckets[level]:
            summary.append(f"{level.capitalize()}: {len(buckets[level])}")
    return summary


def _select_profile(root: Path, profiles: Sequence[ProjectProfile], selector: Optional[str]) -> ProjectProfile:
    if not profiles:
        raise ValueError("No supported projects discovered.")

    if selector:
        resolved = (root / selector).resolve()
        for profile in profiles:
            if profile.root.resolve() == resolved or profile.manifest_path.resolve() == resolved:
                return profile
        selector_normalised = selector.replace("\\", "/")
        for profile in profiles:
            if selector_normalised in _profile_tokens(root, profile):
                return profile
        available = ", ".join(_profile_display(root, profile) for profile in profiles)
        raise ValueError(f"Project '{selector}' not found. Available choices: {available}")

    if len(profiles) == 1:
        return profiles[0]

    for profile in profiles:
        if profile.root == root or profile.manifest_path.parent == root:
            return profile

    return profiles[0]


def _profile_tokens(root: Path, profile: ProjectProfile) -> Set[str]:
    tokens = {
        str(profile.root.resolve()),
        str(profile.manifest_path.resolve()),
        str(profile.root),
        str(profile.manifest_path),
        profile.root.name,
        profile.manifest_path.name,
    }
    relative_root = _safe_relative(profile.root, root)
    if relative_root:
        tokens.add(relative_root)
    relative_manifest = _safe_relative(profile.manifest_path, root)
    if relative_manifest:
        tokens.add(relative_manifest)
    return {token.replace("\\", "/") for token in tokens}


def _profile_display(root: Path, profile: ProjectProfile) -> str:
    relative = _safe_relative(profile.root, root)
    location = relative or str(profile.root)
    return f"{profile.language} ({location})"


def _safe_relative(path: Path, root: Path) -> Optional[str]:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
