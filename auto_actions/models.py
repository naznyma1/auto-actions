"""Core data models used across the Auto Actions package."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(slots=True)
class Dependency:
    """Represents a single dependency in the repository graph."""

    name: str
    version: Optional[str] = None
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class ProjectProfile:
    """Descriptor capturing how to build and test a project."""

    root: Path
    language: str
    manifest_path: Path
    dependencies: List[Dependency]
    test_command: Optional[str] = None
    build_command: Optional[str] = None
    package_manager: Optional[str] = None
    lint_commands: List[str] = field(default_factory=list)
    dependency_metadata: Dict[str, Dict[str, object]] = field(default_factory=dict)
    workspace_root: Optional[Path] = None


@dataclass(slots=True)
class DependencyGraph:
    """Directed graph describing dependencies between packages."""

    project: ProjectProfile
    adjacency: Dict[str, List[str]]
    nodes: Dict[str, Dependency]

    def to_dict(self) -> Dict[str, object]:
        """Return a JSON-serialisable dictionary representation."""

        return {
            "project": {
                "language": self.project.language,
                "root": str(self.project.root),
                "manifest_path": str(self.project.manifest_path),
                "test_command": self.project.test_command,
                "build_command": self.project.build_command,
                "package_manager": self.project.package_manager,
                "lint_commands": self.project.lint_commands,
                "workspace_root": str(self.project.workspace_root) if self.project.workspace_root else None,
            },
            "nodes": [
                {
                    "name": dep.name,
                    "version": dep.version,
                    "metadata": dep.metadata,
                }
                for dep in self.nodes.values()
            ],
            "adjacency": self.adjacency,
        }

    def to_mermaid(self) -> str:
        """Return a Mermaid flowchart representation for documentation."""

        lines = ["graph TD"]
        root_node = f"{self.project.root.name}[{self.project.root.name}]"
        lines.append(root_node)
        for dependency in self.nodes.values():
            if dependency.name == self.project.root.name:
                continue
            label = dependency.name
            if dependency.version:
                label = f"{label}\\n{dependency.version}"
            dep_node = f"{dependency.name}[{label}]"
            lines.append(dep_node)
        for source, targets in self.adjacency.items():
            for target in targets:
                lines.append(f"{source} --> {target}")
        return "\n".join(dict.fromkeys(lines))
