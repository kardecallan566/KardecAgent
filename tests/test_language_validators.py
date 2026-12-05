from pathlib import Path

from kardecagent.project import language_validators


def test_discovers_offline_rust_checks_only_when_toolchain_is_available(tmp_path: Path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    available = {"cargo", "rustfmt"}
    monkeypatch.setattr(language_validators.shutil, "which", lambda name: f"/tools/{name}" if name in available else None)

    checks = language_validators.discover_language_commands(tmp_path)

    assert checks == [
        {"language": "rust", "kind": "typecheck", "command": "cargo check --offline"},
        {"language": "rust", "kind": "test", "command": "cargo test --offline"},
        {"language": "rust", "kind": "lint", "command": "cargo fmt --all -- --check"},
    ]


def test_does_not_claim_rust_checks_when_cargo_is_missing(tmp_path: Path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "sample"\n', encoding="utf-8")
    monkeypatch.setattr(language_validators.shutil, "which", lambda _name: None)

    assert language_validators.discover_language_commands(tmp_path) == []


def test_discovers_configured_python_tools_without_installing_them(tmp_path: Path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "sample"\n[tool.ruff]\nline-length = 88\n[tool.mypy]\nstrict = true\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(language_validators.shutil, "which", lambda name: f"/tools/{name}" if name in {"ruff", "mypy"} else None)

    checks = language_validators.discover_language_commands(tmp_path)

    assert checks == [
        {"language": "python", "kind": "lint", "command": "ruff check ."},
        {"language": "python", "kind": "typecheck", "command": "mypy ."},
    ]


def test_discovers_typescript_compiler_only_with_project_config_and_installed_tool(tmp_path: Path, monkeypatch):
    (tmp_path / "package.json").write_text('{"scripts": {}, "devDependencies": {}}', encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}}', encoding="utf-8")
    monkeypatch.setattr(language_validators.shutil, "which", lambda name: f"/tools/{name}" if name == "tsc" else None)

    checks = language_validators.discover_language_commands(tmp_path)

    assert checks == [
        {"language": "typescript", "kind": "typecheck", "command": "tsc --noEmit"},
    ]


def test_does_not_duplicate_project_package_scripts(tmp_path: Path, monkeypatch):
    (tmp_path / "package.json").write_text(
        '{"scripts": {"typecheck": "tsc --noEmit", "lint": "eslint ."}}',
        encoding="utf-8",
    )
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    (tmp_path / "eslint.config.js").write_text("export default [];", encoding="utf-8")
    monkeypatch.setattr(language_validators.shutil, "which", lambda name: f"/tools/{name}")

    assert language_validators.discover_language_commands(tmp_path) == []


def test_discovers_nested_python_and_node_validators_with_working_directories(tmp_path: Path, monkeypatch):
    (tmp_path / "package.json").write_text('{"scripts": {}}', encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    nested_python = tmp_path / "services" / "api"
    nested_python.mkdir(parents=True)
    (nested_python / "pyproject.toml").write_text(
        '[project]\\nname = "api"\\n[tool.ruff]\\nline-length = 88\\n',
        encoding="utf-8",
    )
    nested_node = tmp_path / "apps" / "dashboard"
    nested_node.mkdir(parents=True)
    (nested_node / "package.json").write_text('{"scripts": {}}', encoding="utf-8")
    (nested_node / "tsconfig.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        language_validators.shutil, "which",
        lambda name: f"/tools/{name}" if name in {"tsc", "ruff"} else None,
    )

    checks = language_validators.discover_language_commands(tmp_path)

    assert checks == [
        {"language": "typescript", "kind": "typecheck", "command": "tsc --noEmit"},
        {"language": "typescript", "kind": "typecheck", "command": "tsc --noEmit", "working_directory": "apps/dashboard"},
        {"language": "python", "kind": "lint", "command": "ruff check .", "working_directory": "services/api"},
    ]


def test_nested_workspace_discovery_skips_generated_and_symlink_directories(tmp_path: Path):
    from kardecagent.project.workspaces import discover_project_workspaces

    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    generated = tmp_path / "node_modules" / "fake"
    generated.mkdir(parents=True)
    (generated / "package.json").write_text("{}", encoding="utf-8")
    real = tmp_path / "packages" / "real"
    real.mkdir(parents=True)
    (real / "Cargo.toml").write_text('[package]\\nname="real"\\n', encoding="utf-8")
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    (outside / "pyproject.toml").write_text('[project]\\nname="outside"\\n', encoding="utf-8")
    link = tmp_path / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass

    workspaces = discover_project_workspaces(tmp_path)

    assert [item["path"] for item in workspaces] == ["", "packages/real"]
