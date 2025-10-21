"""Utilities for transforming project metadata into dependency graphs."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, Iterable, List, Optional

from .models import Dependency, DependencyGraph, ProjectProfile


def build_dependency_graph(profile: ProjectProfile) -> DependencyGraph:
    """Create an enriched dependency graph for the provided project profile."""

    metadata_map = _build_metadata_map(profile)
    adjacency: Dict[str, List[str]] = defaultdict(list)
    nodes: Dict[str, Dependency] = {}

    root_name = profile.root.name
    nodes[root_name] = Dependency(name=root_name, version=None, metadata={"relation": "root", "depth": 0})

    visited_depths: Dict[str, int] = {}

    for dependency in profile.dependencies:
        entry = metadata_map.get(dependency.name, {})
        node_metadata = _compose_metadata(entry, dependency.metadata, relation="direct", depth=1)
        node = _ensure_node(
            nodes,
            dependency.name,
            version=entry.get("version") or dependency.version,
            metadata=node_metadata,
        )
        node.metadata["risk"] = node.metadata.get("risk") or _assess_dependency_risk(node.version, node.metadata)
        adjacency[root_name].append(dependency.name)
        visited_depths[dependency.name] = 1
        _expand_nested_dependencies(
            metadata_map,
            nodes,
            adjacency,
            parent_name=dependency.name,
            depth=2,
            visited_depths=visited_depths,
        )

    adjacency[root_name] = _deduplicate(adjacency[root_name])
    for name, children in list(adjacency.items()):
        if name == root_name:
            continue
        adjacency[name] = _deduplicate(children)

    return DependencyGraph(project=profile, adjacency=dict(adjacency), nodes=nodes)


def _build_metadata_map(profile: ProjectProfile) -> Dict[str, Dict[str, object]]:
    metadata_map: Dict[str, Dict[str, object]] = {
        name: dict(info) for name, info in profile.dependency_metadata.items()
    }

    for dependency in profile.dependencies:
        entry = metadata_map.setdefault(dependency.name, {})
        if dependency.version and "version" not in entry:
            entry["version"] = dependency.version
        for key, value in dependency.metadata.items():
            if key == "requires":
                entry["requires"] = _merge_requires(entry.get("requires"), value)
            else:
                entry[key] = value

    for info in metadata_map.values():
        if "requires" in info:
            info["requires"] = _merge_requires(None, info["requires"])

    return metadata_map


def _expand_nested_dependencies(
    metadata_map: Dict[str, Dict[str, object]],
    nodes: Dict[str, Dependency],
    adjacency: Dict[str, List[str]],
    *,
    parent_name: str,
    depth: int,
    visited_depths: Dict[str, int],
) -> None:
    entry = metadata_map.get(parent_name, {})
    parent_node = nodes.get(parent_name)
    requirements = _collect_requires(entry, parent_node)
    if not requirements:
        return

    adjacency.setdefault(parent_name, [])

    for requirement in requirements:
        name = requirement.get("name")
        if not name or name == parent_name:
            continue

        entry_info = metadata_map.get(name, {})
        node_metadata = _compose_metadata(entry_info, requirement, relation="transitive", depth=depth)
        node = _ensure_node(
            nodes,
            name,
            version=entry_info.get("version") or requirement.get("version"),
            metadata=node_metadata,
        )
        if "risk" not in node.metadata:
            node.metadata["risk"] = _assess_dependency_risk(node.version, node.metadata)

        adjacency[parent_name].append(name)

        previous_depth = visited_depths.get(name)
        if previous_depth is not None and previous_depth <= depth:
            continue

        visited_depths[name] = depth
        _expand_nested_dependencies(
            metadata_map,
            nodes,
            adjacency,
            parent_name=name,
            depth=depth + 1,
            visited_depths=visited_depths,
        )


def _compose_metadata(
    entry: Dict[str, object],
    extra: Optional[object],
    *,
    relation: str,
    depth: int,
) -> Dict[str, object]:
    metadata: Dict[str, object] = {}

    for key, value in entry.items():
        if key in {"requires", "version"}:
            continue
        metadata[key] = value

    requested_version = None
    if isinstance(extra, dict):
        requested_version = extra.get("version") if isinstance(extra.get("version"), str) else None
        for key, value in extra.items():
            if key in {"name", "requires"}:
                continue
            if key == "version":
                continue
            metadata[key] = value

    if "requires" in entry:
        metadata["requires"] = entry["requires"]

    if requested_version and requested_version != entry.get("version"):
        metadata.setdefault("requested_version", requested_version)

    metadata["relation"] = relation
    metadata["depth"] = depth
    return metadata


def _collect_requires(entry: Dict[str, object], node: Optional[Dependency]) -> List[Dict[str, object]]:
    requirements: List[Dict[str, object]] = []

    if "requires" in entry:
        requirements = _merge_requires(requirements, entry["requires"])

    if node and "requires" in node.metadata:
        requirements = _merge_requires(requirements, node.metadata["requires"])

    return requirements


def _ensure_node(
    nodes: Dict[str, Dependency],
    name: str,
    *,
    version: Optional[str],
    metadata: Dict[str, object],
) -> Dependency:
    node = nodes.get(name)
    if node is None:
        node = Dependency(name=name, version=version, metadata=dict(metadata))
        nodes[name] = node
        return node

    if version and not node.version:
        node.version = version

    for key, value in metadata.items():
        if key == "requires":
            node.metadata["requires"] = _merge_requires(node.metadata.get("requires"), value)
            continue
        if key == "depth":
            existing_depth = node.metadata.get("depth")
            if isinstance(existing_depth, int) and isinstance(value, int):
                node.metadata["depth"] = min(existing_depth, value)
            else:
                node.metadata["depth"] = value
            continue
        if key == "relation":
            if node.metadata.get("relation") == "direct" and value != "direct":
                continue
            node.metadata.setdefault("relation", value)
            continue
        node.metadata.setdefault(key, value)

    return node


def _merge_requires(existing, additional) -> List[Dict[str, object]]:
    merged: Dict[str, Dict[str, object]] = {}

    for item in _normalize_requires(existing):
        merged[item["name"]] = dict(item)

    for item in _normalize_requires(additional):
        name = item["name"]
        target = merged.setdefault(name, {"name": name})
        for key, value in item.items():
            if key == "name":
                continue
            target.setdefault(key, value)

    return list(merged.values())


def _normalize_requires(value) -> List[Dict[str, object]]:
    if value is None:
        return []
    if isinstance(value, list):
        result: List[Dict[str, object]] = []
        for item in value:
            if isinstance(item, dict):
                name = item.get("name") or item.get("package") or item.get("dependency")
                if not name:
                    continue
                entry = {"name": name}
                for key, val in item.items():
                    if key in {"name", "package", "dependency"}:
                        continue
                    entry[key] = val
                result.append(entry)
            elif isinstance(item, str):
                result.append({"name": item})
            else:
                result.append({"name": str(item)})
        return result
    if isinstance(value, dict):
        return [
            {"name": name, **({"version": str(ver)} if ver not in (None, "*") else {})}
            for name, ver in value.items()
        ]
    if isinstance(value, str):
        return [{"name": value}]
    if isinstance(value, Iterable):
        return [{"name": str(item)} for item in value]
    return []


def _assess_dependency_risk(version: Optional[str], metadata: Dict[str, object]) -> str:
    requested = metadata.get("requested_version")
    candidate = str(requested or version or "")
    if not candidate:
        return "unknown"

    lowered = candidate.lower()

    if lowered in {"latest", "next"} or "*" in candidate:
        return "high"
    if any(symbol in candidate for symbol in (">", "<")):
        return "high"
    if candidate.startswith("^") or candidate.startswith("~"):
        return "medium"
    return "low"


def _deduplicate(values: List[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
