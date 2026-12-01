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
