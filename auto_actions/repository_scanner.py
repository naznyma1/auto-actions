"""Repository scanning utilities to detect project metadata and dependencies."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

from .models import Dependency, ProjectProfile

try:  # pragma: no cover - import guard
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - optional dependency
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:
        tomllib = None  # type: ignore


def discover_project(root: Path) -> Optional[ProjectProfile]:
    """Detect the dominant project type within *root*.

    Parameters
    ----------
    root:
        Repository root directory.
    """

    projects = discover_projects(root, include_subdirectories=False)
    return projects[0] if projects else None


def _analyze_node_project(root: Path) -> Optional[ProjectProfile]:
    package_json = root / "package.json"
    if not package_json.exists():
        return None

    data = json.loads(package_json.read_text())
    dependencies = _collect_node_dependencies(data)
    dependency_metadata = _collect_node_dependency_metadata(root)
    scripts = data.get("scripts", {})

    package_manager = _detect_node_package_manager(root)
    test_command = _node_script_command(package_manager, "test") if "test" in scripts else None
    build_command = _node_script_command(package_manager, "build") if "build" in scripts else None
    lint_commands: List[str] = []
    if "lint" in scripts:
        lint_commands.append(_node_script_command(package_manager, "lint"))

    return ProjectProfile(
        root=root,
        language="node",
        manifest_path=package_json,
        dependencies=dependencies,
        test_command=test_command,
        build_command=build_command,
        package_manager=package_manager,
        dependency_metadata=dependency_metadata,
        lint_commands=lint_commands,
    )


def _collect_node_dependencies(data: dict) -> List[Dependency]:
    dependencies: List[Dependency] = []
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        for name, version in data.get(section, {}).items():
            dependencies.append(
                Dependency(
                    name=name,
                    version=str(version),
                    metadata={"scope": section},
                )
            )
    return dependencies


def _collect_node_dependency_metadata(root: Path) -> Dict[str, Dict[str, object]]:
    metadata: Dict[str, Dict[str, object]] = {}
    lock_path = root / "package-lock.json"
    if lock_path.exists():
        try:
            lock_data = json.loads(lock_path.read_text())
        except json.JSONDecodeError:
            lock_data = {}
        if isinstance(lock_data, dict):
            packages = lock_data.get("packages")
            if isinstance(packages, dict):
                _walk_npm_lock_packages(packages, metadata)
            dependencies = lock_data.get("dependencies")
            if isinstance(dependencies, dict):
                _walk_npm_lock_dependencies(dependencies, metadata)
    return metadata


def _detect_node_package_manager(root: Path) -> str:
    if (root / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (root / "yarn.lock").exists():
        return "yarn"
    if (root / "bun.lockb").exists():
        return "bun"
    return "npm"


def _node_script_command(package_manager: str, script: str) -> str:
    manager = package_manager.lower()
    if manager == "npm":
        return f"npm run {script}"
    if manager == "yarn":
        return f"yarn {script}"
    if manager == "pnpm":
        return f"pnpm {script}"
    if manager == "bun":
        return f"bun run {script}"
    return f"npm run {script}"


def _walk_npm_lock_packages(packages: Dict[str, object], metadata: Dict[str, Dict[str, object]]) -> None:
    for key, value in packages.items():
        if not isinstance(value, dict):
            continue
        name = value.get("name")
        if not name and isinstance(key, str) and "node_modules/" in key:
            name = key.split("node_modules/", 1)[1]
        if not name or name == "":
            continue
        entry = metadata.setdefault(name, {})
        if "version" in value:
            entry["version"] = str(value["version"])
        if "resolved" in value:
            entry["resolved"] = value["resolved"]
        if "integrity" in value:
            entry["integrity"] = value["integrity"]
        if value.get("license"):
            entry["license"] = value["license"]
        if value.get("dev"):
            entry["scope"] = "dev"
        if "dependencies" in value:
            entry["requires"] = _merge_requirement_entries(entry.get("requires"), value["dependencies"])


def _walk_npm_lock_dependencies(dependencies: Dict[str, object], metadata: Dict[str, Dict[str, object]]) -> None:
    for name, info in dependencies.items():
        if not isinstance(info, dict):
            continue
        entry = metadata.setdefault(name, {})
        if "version" in info:
            entry["version"] = str(info["version"])
        if "resolved" in info:
            entry["resolved"] = info["resolved"]
        if "integrity" in info:
            entry["integrity"] = info["integrity"]
        if info.get("dev"):
            entry["scope"] = "dev"
        if "requires" in info:
            entry["requires"] = _merge_requirement_entries(entry.get("requires"), info["requires"])
        if "dependencies" in info:
            child_dependencies = info["dependencies"]
            if isinstance(child_dependencies, dict):
                _walk_npm_lock_dependencies(child_dependencies, metadata)


def _merge_requirement_entries(existing, additional) -> List[Dict[str, object]]:
    merged: Dict[str, Dict[str, object]] = {
        item["name"]: dict(item)
        for item in _normalise_requirement_list(existing)
    }

    for item in _normalise_requirement_list(additional):
        name = item["name"]
        entry = merged.setdefault(name, {"name": name})
        for key, value in item.items():
            if key == "name":
                continue
            entry.setdefault(key, value)

    return list(merged.values())


def _normalise_requirement_list(value) -> List[Dict[str, object]]:
    if value is None:
        return []
    if isinstance(value, list):
        result: List[Dict[str, object]] = []
        for item in value:
            if isinstance(item, dict):
                name = item.get("name") or item.get("package")
                if not name:
                    continue
                entry = {"name": name}
                for key, val in item.items():
                    if key in {"name", "package"}:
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


def _analyze_python_project(root: Path) -> Optional[ProjectProfile]:
    pyproject = root / "pyproject.toml"
    requirements = root / "requirements.txt"

    if pyproject.exists():
        if tomllib:
            data = tomllib.loads(pyproject.read_text())  # type: ignore[arg-type]
            project = data.get("project", {})
            dependencies = _normalise_python_dependencies(project.get("dependencies", []))
            optional_deps = project.get("optional-dependencies", {})
            for key, values in optional_deps.items():
                dependencies.extend(
                    Dependency(name=_extract_name(value), version=_extract_specifier(value), metadata={"group": key})
                    for value in values
                )
        else:
            dependencies = list(_parse_pyproject_dependencies_fallback(pyproject.read_text()))
        test_command = _guess_python_test_command(dependencies)
        build_command = "python -m build" if (root / "setup.cfg").exists() else None
        lint_commands = _guess_python_lint_commands(dependencies)

        return ProjectProfile(
            root=root,
            language="python",
            manifest_path=pyproject,
            dependencies=dependencies,
            test_command=test_command,
            build_command=build_command,
            package_manager="pip",
            lint_commands=lint_commands,
        )

    if requirements.exists():
        dependencies = list(_parse_requirements(requirements.read_text().splitlines()))
        test_command = _guess_python_test_command(dependencies)
        lint_commands = _guess_python_lint_commands(dependencies)
        return ProjectProfile(
            root=root,
            language="python",
            manifest_path=requirements,
            dependencies=dependencies,
            test_command=test_command,
            build_command=None,
            package_manager="pip",
            lint_commands=lint_commands,
        )

    return None


def _normalise_python_dependencies(values: Iterable[str]) -> List[Dependency]:
    dependencies: List[Dependency] = []
    for value in values:
        name = _extract_name(value)
        dependencies.append(
            Dependency(
                name=name,
                version=_extract_specifier(value),
                metadata={},
            )
        )
    return dependencies


def _parse_requirements(lines: Iterable[str]) -> Iterable[Dependency]:
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        marker_split = stripped.split(";", 1)
        requirement = marker_split[0]
        version = _extract_specifier(requirement)
        name = _extract_name(requirement)
        yield Dependency(name=name, version=version, metadata={})


def _extract_specifier(requirement: str) -> Optional[str]:
    for operator in ("==", "~=", ">=", "<=", ">", "<"):
        if operator in requirement:
            return requirement.split(operator, 1)[1].strip()
    return None


def _extract_name(requirement: str) -> str:
    cleaned = requirement.strip().strip("\"'")
    for operator in ("==", "~=", ">=", "<=", ">", "<"):
        if operator in cleaned:
            return cleaned.split(operator, 1)[0].strip()
    if " " in cleaned:
        return cleaned.split(" ", 1)[0].strip()
    return cleaned


def _parse_pyproject_dependencies_fallback(contents: str) -> Iterable[Dependency]:
    """Best-effort parser for pyproject.toml dependency arrays without tomllib."""

    within_project = False
    within_deps = False
    for raw_line in contents.splitlines():
        line = raw_line.strip()
        if line.startswith("[") and "]" in line:
            within_project = line == "[project]"
            continue
        if not within_project:
            continue
        if line.startswith("dependencies"):
            if line.endswith("]"):
                values = line.split("[", 1)[1].rsplit("]", 1)[0]
                for value in _split_toml_array(values):
                    yield Dependency(name=_extract_name(value), version=_extract_specifier(value), metadata={})
            else:
                within_deps = True
            continue
        if within_deps:
            if line.startswith("]"):
                within_deps = False
                continue
            value = line.rstrip(",")
            if value:
                yield Dependency(name=_extract_name(value), version=_extract_specifier(value), metadata={})


def _split_toml_array(value: str) -> List[str]:
    pattern = re.compile(r"(?P<item>'[^']*'|\"[^\"]*\"|[^,]+)")
    return [match.group("item").strip().strip("\"'") for match in pattern.finditer(value) if match.group("item").strip()]


def _guess_python_test_command(dependencies: Iterable[Dependency]) -> Optional[str]:
    dependency_names = {dep.name.lower() for dep in dependencies}
    if "pytest" in dependency_names:
        return "pytest"
    if "tox" in dependency_names:
        return "tox"
    if "nose" in dependency_names or "nose2" in dependency_names:
        return "nose2"
    return None


def _guess_python_lint_commands(dependencies: Iterable[Dependency]) -> List[str]:
    dependency_names = {dep.name.lower() for dep in dependencies}
    commands: List[str] = []
    if "ruff" in dependency_names:
        commands.append("ruff check .")
    if "flake8" in dependency_names:
        commands.append("flake8")
    return commands


def _analyze_go_project(root: Path) -> Optional[ProjectProfile]:
    go_mod = root / "go.mod"
    if not go_mod.exists():
        return None

    dependencies: List[Dependency] = []
    for line in go_mod.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("require "):
            stripped = stripped[len("require "):]
        if stripped.startswith("(") or stripped.startswith(")"):
            continue
        if not stripped or stripped.startswith("//"):
            continue
        parts = stripped.split()
        if len(parts) >= 2:
            dependencies.append(Dependency(name=parts[0], version=parts[1]))

    return ProjectProfile(
        root=root,
        language="go",
        manifest_path=go_mod,
        dependencies=dependencies,
        test_command="go test ./...",
        build_command="go build ./...",
        package_manager="go",
        lint_commands=["go vet ./..."],
    )


def _analyze_rust_project(root: Path) -> Optional[ProjectProfile]:
    cargo_toml = root / "Cargo.toml"
    if not cargo_toml.exists():
        return None

    dependencies = _parse_cargo_dependencies(cargo_toml)
    dependency_metadata = _collect_cargo_lock_metadata(root)

    return ProjectProfile(
        root=root,
        language="rust",
        manifest_path=cargo_toml,
        dependencies=dependencies,
        test_command="cargo test",
        build_command="cargo build",
        package_manager="cargo",
        dependency_metadata=dependency_metadata,
        lint_commands=[
            "cargo fmt --all -- --check",
            "cargo clippy --all-targets --all-features -- -D warnings",
        ],
    )


def _analyze_maven_project(root: Path) -> Optional[ProjectProfile]:
    pom_xml = root / "pom.xml"
    if not pom_xml.exists():
        return None

    try:
        tree = ET.parse(pom_xml)
        root_element = tree.getroot()
    except ET.ParseError:
        return None

    namespace = _xml_namespace(root_element)
    dependency_path = f".//{namespace}dependency" if namespace else ".//dependency"

    dependencies: List[Dependency] = []
    for dependency_elem in root_element.findall(dependency_path):
        group = dependency_elem.findtext(f"{namespace}groupId") if namespace else dependency_elem.findtext("groupId")
        artifact = dependency_elem.findtext(f"{namespace}artifactId") if namespace else dependency_elem.findtext("artifactId")
        version = dependency_elem.findtext(f"{namespace}version") if namespace else dependency_elem.findtext("version")
        scope = dependency_elem.findtext(f"{namespace}scope") if namespace else dependency_elem.findtext("scope")
        if not artifact:
            continue
        name = f"{group}:{artifact}" if group else artifact
        metadata: Dict[str, str] = {}
        if scope:
            metadata["scope"] = scope
        dependencies.append(Dependency(name=name, version=version, metadata=metadata))

    test_command = "mvn -B test"
    build_command = "mvn -B package"
    if (root / "mvnw").exists():
        test_command = "./mvnw test -B"
        build_command = "./mvnw package -B"

    return ProjectProfile(
        root=root,
        language="java",
        manifest_path=pom_xml,
        dependencies=dependencies,
        test_command=test_command,
        build_command=build_command,
        package_manager="maven",
    )


def _analyze_gradle_project(root: Path) -> Optional[ProjectProfile]:
    gradle_build = None
    for candidate in ("build.gradle.kts", "build.gradle"):
        path = root / candidate
        if path.exists():
            gradle_build = path
            break
    if gradle_build is None:
        return None

    dependencies = _parse_gradle_dependencies(gradle_build.read_text())
    use_wrapper = (root / "gradlew").exists()
    runner = "./gradlew" if use_wrapper else "gradle"

    return ProjectProfile(
        root=root,
        language="java",
        manifest_path=gradle_build,
        dependencies=dependencies,
        test_command=f"{runner} test",
        build_command=f"{runner} build",
        package_manager="gradle",
    )


def _analyze_dotnet_project(root: Path) -> Optional[ProjectProfile]:
    csproj_files = sorted(root.glob("*.csproj"))
    if not csproj_files:
        return None
    csproj = csproj_files[0]

    try:
        tree = ET.parse(csproj)
        root_element = tree.getroot()
    except ET.ParseError:
        return None

    namespace = _xml_namespace(root_element)
    package_reference_path = f".//{namespace}PackageReference" if namespace else ".//PackageReference"

    dependencies: List[Dependency] = []
    for reference in root_element.findall(package_reference_path):
        name = reference.get("Include") or reference.get("Update")
        version = reference.get("Version") or reference.findtext(f"{namespace}Version") if namespace else reference.findtext("Version")
        if not name:
            continue
        dependencies.append(
            Dependency(
                name=name,
                version=version or None,
                metadata={"scope": "PackageReference"},
            )
        )

    return ProjectProfile(
        root=root,
        language="dotnet",
        manifest_path=csproj,
        dependencies=dependencies,
        test_command="dotnet test",
        build_command="dotnet build",
        package_manager="dotnet",
        lint_commands=["dotnet format --verify-no-changes"],
    )


def _parse_cargo_dependencies(manifest: Path) -> List[Dependency]:
    contents = manifest.read_text()
    dependencies: List[Dependency] = []
    if tomllib:
        data = tomllib.loads(contents)  # type: ignore[arg-type]
        for section, scope in (
            ("dependencies", "runtime"),
            ("dev-dependencies", "dev"),
            ("build-dependencies", "build"),
        ):
            for name, value in data.get(section, {}).items():
                dependencies.append(_normalise_cargo_dependency(name, value, scope))
    else:
        dependencies.extend(_parse_cargo_dependencies_fallback(contents))
    return dependencies


def _normalise_cargo_dependency(name: str, value, scope: str) -> Dependency:
    version: Optional[str] = None
    metadata: Dict[str, str] = {"scope": scope}
    if isinstance(value, str):
        version = value
    elif isinstance(value, dict):
        if "version" in value:
            version = str(value["version"])
        for key, val in value.items():
            if key == "version":
                continue
            metadata[key] = _stringify(val)
    else:
        version = _stringify(value)
    return Dependency(name=name, version=version, metadata=metadata)


def _parse_cargo_dependencies_fallback(contents: str) -> Iterable[Dependency]:
    dependencies: List[Dependency] = []
    current_scope = None
    for line in contents.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.strip("[]")
            if section in ("dependencies", "dev-dependencies", "build-dependencies"):
                current_scope = {
                    "dependencies": "runtime",
                    "dev-dependencies": "dev",
                    "build-dependencies": "build",
                }[section]
            else:
                current_scope = None
            continue
        if current_scope is None or "=" not in stripped:
            continue
        name, raw_value = stripped.split("=", 1)
        name = name.strip().strip("\"'")
        raw_value = raw_value.strip()
        version = None
        metadata: Dict[str, str] = {"scope": current_scope}
        if raw_value.startswith("{") and raw_value.endswith("}"):
            inner = raw_value.strip("{} ")
            for item in inner.split(","):
                key, _, value = item.partition("=")
                key = key.strip()
                value = value.strip().strip("\"'")
                if key == "version":
                    version = value
                else:
                    metadata[key] = value
        else:
            version = raw_value.strip("\"'")
        dependencies.append(Dependency(name=name, version=version, metadata=metadata))
    return dependencies


def _collect_cargo_lock_metadata(root: Path) -> Dict[str, Dict[str, object]]:
    lock_path = root / "Cargo.lock"
    if not lock_path.exists():
        return {}

    contents = lock_path.read_text()
    if tomllib:
        data = tomllib.loads(contents)  # type: ignore[arg-type]
        packages = data.get("package", [])
        if isinstance(packages, list):
            return _normalise_cargo_lock_packages(packages)
    return _parse_cargo_lock_fallback(contents)


def _normalise_cargo_lock_packages(packages: Iterable[object]) -> Dict[str, Dict[str, object]]:
    metadata: Dict[str, Dict[str, object]] = {}
    for package in packages:
        if not isinstance(package, dict):
            continue
        name = package.get("name")
        if not name:
            continue
        entry = metadata.setdefault(str(name), {})
        if package.get("version"):
            entry["version"] = str(package["version"])
        if package.get("source"):
            entry["source"] = str(package["source"])
        if package.get("checksum"):
            entry["checksum"] = str(package["checksum"])
        dependencies = package.get("dependencies", [])
        if dependencies:
            entry["requires"] = _merge_requirement_entries(entry.get("requires"), _parse_cargo_dependency_entries(dependencies))
    return metadata


def _parse_cargo_lock_fallback(contents: str) -> Dict[str, Dict[str, object]]:
    metadata: Dict[str, Dict[str, object]] = {}
    current_name: Optional[str] = None
    collecting_deps = False
    dep_buffer: List[str] = []

    for raw_line in contents.splitlines():
        line = raw_line.strip()
        if line == "[[package]]":
            current_name = None
            collecting_deps = False
            dep_buffer = []
            continue
        if current_name is None:
            if line.startswith("name ="):
                current_name = line.split("=", 1)[1].strip().strip('"')
                metadata.setdefault(current_name, {})
            continue
        if line.startswith("version ="):
            metadata[current_name]["version"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("source ="):
            metadata[current_name]["source"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("checksum ="):
            metadata[current_name]["checksum"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("dependencies = ["):
            collecting_deps = True
            dep_buffer = [line[len("dependencies = ["):]]
            if dep_buffer[-1].rstrip().endswith("]"):
                collecting_deps = False
                dep_buffer[-1] = dep_buffer[-1].rsplit("]", 1)[0]
                metadata[current_name]["requires"] = _merge_requirement_entries(
                    metadata[current_name].get("requires"),
                    _parse_cargo_dependency_entries(dep_buffer),
                )
        elif collecting_deps:
            dep_buffer.append(line)
            if line.endswith("]"):
                collecting_deps = False
                dep_buffer[-1] = dep_buffer[-1].rsplit("]", 1)[0]
                metadata[current_name]["requires"] = _merge_requirement_entries(
                    metadata[current_name].get("requires"),
                    _parse_cargo_dependency_entries(dep_buffer),
                )

    return metadata


def _parse_cargo_dependency_entries(entries: Iterable[object]) -> List[Dict[str, object]]:
    requirements: List[Dict[str, object]] = []
    for entry in entries:
        if isinstance(entry, str):
            text = entry.strip().strip(",").strip('"')
        else:
            text = str(entry)
        if not text:
            continue
        parts = text.split()
        name = parts[0]
        version = parts[1] if len(parts) > 1 else None
        requirement: Dict[str, object] = {"name": name}
        if version:
            requirement["version"] = version
        requirements.append(requirement)
    return requirements


def _parse_gradle_dependencies(contents: str) -> List[Dependency]:
    dependencies: List[Dependency] = []
    pattern = re.compile(
        r"(?P<configuration>[A-Za-z0-9_.-]+)\s*(?:\(|\s+)"
        r"(?:\"|')(?P<group>[^:\"']+):(?P<artifact>[^:\"']+):(?P<version>[^\"')\s]+)(?:\"|')"
    )
    for match in pattern.finditer(contents):
        configuration = match.group("configuration")
        group = match.group("group")
        artifact = match.group("artifact")
        version = match.group("version")
        name = f"{group}:{artifact}"
        dependencies.append(
            Dependency(
                name=name,
                version=version,
                metadata={"configuration": configuration},
            )
        )
    return dependencies


def _xml_namespace(element: ET.Element) -> str:
    if element.tag.startswith("{"):
        namespace = element.tag.split("}", 1)[0].strip("{")
        return f"{{{namespace}}}"
    return ""


def _stringify(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return repr(value)


_DETECTORS: Sequence = (
    _analyze_node_project,
    _analyze_python_project,
    _analyze_go_project,
    _analyze_rust_project,
    _analyze_maven_project,
    _analyze_gradle_project,
    _analyze_dotnet_project,
)

_SKIP_DIRECTORIES = {
    "node_modules",
    "vendor",
    "build",
    "dist",
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "target",
    "coverage",
    ".mypy_cache",
}


def discover_projects(
    root: Path,
    *,
    include_subdirectories: bool = True,
    max_depth: int = 2,
) -> List[ProjectProfile]:
    """Discover all supported projects within *root*."""

    root = root.resolve()
    results: List[ProjectProfile] = []
    seen_manifests: Set[Path] = set()

    def _scan_directory(directory: Path, depth: int) -> None:
        for detector in _DETECTORS:
            profile = detector(directory)
            if profile and profile.manifest_path not in seen_manifests:
                results.append(profile)
                seen_manifests.add(profile.manifest_path)
                profile.workspace_root = root
        if not include_subdirectories or depth >= max_depth:
            return
        try:
            entries = list(directory.iterdir())
        except PermissionError:
            return
        for child in entries:
            if not child.is_dir():
                continue
            if _should_skip_directory(child.name):
                continue
            _scan_directory(child, depth + 1)

    _scan_directory(root, 0)
    return results


def _should_skip_directory(name: str) -> bool:
    lowered = name.lower()
    if lowered in _SKIP_DIRECTORIES:
        return True
    return lowered.startswith(".") or lowered.startswith("__")
