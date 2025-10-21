"""GitHub Actions workflow generation utilities.""""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List

from .models import ProjectProfile

WorkflowFactory = Callable[[ProjectProfile, str], str]


def generate_workflow(profile: ProjectProfile, workflow_name: str = "Auto Actions CI") -> str:
    """Generate a GitHub Actions workflow tailored to *profile*."""

    factory = _WORKFLOW_FACTORIES.get(profile.language.lower())
    if not factory:
        raise ValueError(f"Unsupported language '{profile.language}'")
    return factory(profile, workflow_name)


def write_workflow(profile: ProjectProfile, destination: Path, workflow_name: str = "Auto Actions CI") -> Path:
    """Persist workflow content to *destination* creating parents if needed."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(generate_workflow(profile, workflow_name))
    return destination


def _node_workflow(profile: ProjectProfile, workflow_name: str) -> str:
    package_manager = (profile.package_manager or "npm").lower()
    install_commands = {
        "npm": "npm ci",
        "pnpm": "pnpm install",
        "yarn": "yarn install --immutable",
        "bun": "bun install",
    }
    install_cmd = install_commands.get(package_manager, "npm ci")

    steps = [
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-node@v4",
        f"      - name: Install dependencies\n        run: {install_cmd}",
    ]

    test_fallbacks = {
        "npm": "npm test",
        "pnpm": "pnpm test",
        "yarn": "yarn test",
        "bun": "bun test",
    }
    test_cmd = profile.test_command or test_fallbacks.get(package_manager, "npm test")
    steps.append(f"      - name: Run tests\n        run: {test_cmd}")

    if profile.build_command:
        steps.append(f"      - name: Build\n        run: {profile.build_command}")

    steps.extend(_lint_steps(profile.lint_commands))

    return _wrap_workflow(workflow_name, steps, runner="ubuntu-latest")


def _python_workflow(profile: ProjectProfile, workflow_name: str) -> str:
    versions = ["3.9", "3.10", "3.11"]
    install_cmd = "pip install -r requirements.txt"
    if profile.manifest_path.name == "pyproject.toml":
        install_cmd = "pip install build && pip install ."

    steps = [
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-python@v5\n        with:\n          python-version: '{{PY_VERSION}}'",
        f"      - name: Install dependencies\n        run: {install_cmd}",
        f"      - name: Run tests\n        run: {profile.test_command or 'pytest'}",
    ]

    steps.extend(_lint_steps(profile.lint_commands))

    return _wrap_workflow(
        workflow_name,
        steps,
        runner="ubuntu-latest",
        matrix={"python-version": versions},
    )


def _go_workflow(profile: ProjectProfile, workflow_name: str) -> str:
    steps = [
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-go@v5\n        with:\n          go-version: '1.22'",
        "      - name: Download dependencies\n        run: go mod download",
        f"      - name: Run tests\n        run: {profile.test_command or 'go test ./...'}",
    ]

    if profile.build_command:
        steps.append(f"      - name: Build\n        run: {profile.build_command}")

    steps.extend(_lint_steps(profile.lint_commands))

    return _wrap_workflow(workflow_name, steps, runner="ubuntu-latest")


def _wrap_workflow(workflow_name: str, steps: List[str], runner: str, matrix: Dict[str, List[str]] | None = None) -> str:
    header = [
        f"name: {workflow_name}",
        "on:",
        "  push:",
        "    branches: [ main ]",
        "  pull_request:",
        "    branches: [ main ]",
        "",
        "concurrency:",
        "  group: auto-actions-{{GITHUB_REF}}",
        "  cancel-in-progress: true",
        "",
        "jobs:",
        "  build:",
        f"    runs-on: {runner}",
    ]

    if matrix:
        header.extend([
            "    strategy:",
            "      fail-fast: false",
            "      matrix:",
        ])
        for key, values in matrix.items():
            joined = ", ".join(f"'{value}'" for value in values)
            header.append(f"        {key}: [ {joined} ]")

    header.append("    steps:")
    content = "\n".join(header + steps)
    return content + "\n"


def _lint_steps(commands: List[str]) -> List[str]:
    steps: List[str] = []
    for index, command in enumerate(commands, start=1):
        label = "Lint" if len(commands) == 1 else f"Lint ({index})"
        steps.append(f"      - name: {label}\n        run: {command}")
    return steps


_WORKFLOW_FACTORIES: Dict[str, WorkflowFactory] = {
    "node": _node_workflow,
    "python": _python_workflow,
    "go": _go_workflow,
}
