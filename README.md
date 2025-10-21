# Auto Actions

Auto Actions is a lightweight assistant that inspects application repositories, builds a basic dependency graph, and scaffolds GitHub Actions workflows tailored to the detected stack. It helps bootstrap CI/CD pipelines quickly without hand-crafting workflow files from scratch.

## Features
- Detects Node.js (npm/pnpm/yarn/bun), Python (requirements.txt / pyproject), and Go modules automatically.
- Produces a dependency summary as JSON, Mermaid graph text, or a human-readable report.
- Generates opinionated GitHub Actions workflows with sensible defaults for build and test steps, including Python version matrices.
- Offers a single command to both analyse dependencies and emit a ready-to-commit workflow under .github/workflows/.
- Ships as a CLI so it can run locally or within automation.

## Getting Started
    # Optional: create and activate a virtual environment
    python3 -m venv .venv
    source .venv/bin/activate

    # Install the tool in editable mode
    pip install -e .

Once installed, the auto-actions command becomes available (python -m auto_actions works as well).

## Commands
### Scan the repository
    auto-actions scan --path /path/to/repo --format json

Outputs dependency metadata. Supported formats: json, mermaid, text. Provide --output to write the result to a file instead of stdout.

### Generate a GitHub Actions workflow
    auto-actions generate-ci --path /path/to/repo --output .github/workflows/ci.yml

Creates a workflow tuned to the detected stack. Use --stdout to preview without writing a file and --name to customise the workflow title.

### Combined analysis
    auto-actions analyze --path /path/to/repo --graph-output graph.json --workflow-output .github/workflows/auto-actions.yml

Runs the scan and writes both the dependency graph (JSON) and the workflow.

## Architecture
- repository_scanner.py inspects manifests such as package.json, pyproject.toml, go.mod and emits a ProjectProfile describing dependencies and canonical build or test commands.
- dependency_graph.py turns the profile into a simple adjacency list that can be serialised or rendered as Mermaid markup.
- pipeline_generator.py maps the profile to templated GitHub Actions workflows, taking package manager nuances into account.
- cli.py wires everything into a user-friendly command line.

The design keeps language-specific logic modular so new detectors or workflow templates can be slotted in with minimal changes.

## Extending
1. Add a detector in repository_scanner.py that recognises new manifest files and returns a ProjectProfile.
2. Register a workflow factory in pipeline_generator.py for the new ProjectProfile.language.
3. Update the CLI if new commands or options are required.

## Limitations
- Dependency graphs are currently shallow (direct dependencies only). Enrich the Dependency.metadata field with nested requirements to express deeper graphs.
- The workflow templates provide sensible defaults but may need further tuning (for example matrix sizes, caching, deployment stages) for production use.
- Python pyproject.toml parsing falls back to a lightweight parser when tomllib is unavailable; highly customised TOML structures may require enhancement.

## Planned Enhancements
- **Improve detection coverage**: add detectors for additional ecosystems (e.g. Java, .NET, Rust) and support multi-package repositories.
- **Richer dependency graph**: include transitive dependencies, metadata (licenses, risk), and graph analytics such as cycle alerts.
- **Smarter workflow templates**: expand workflow stages, caching, and customisable step presets to cover more CI/CD patterns.
- **Performance boosts**: parallelise manifest parsing, cache expensive reads, and watch file changes to rerun only affected scans.

## License
MIT
