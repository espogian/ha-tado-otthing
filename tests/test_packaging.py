"""Packaging, AST, pure-core isolation, and translation consistency checks."""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = ROOT / "custom_components" / "tado_otthing"


def test_json_manifests_and_translations() -> None:
    manifest = json.loads((INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == "tado_otthing"
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "local_push"
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])

    icon_path = INTEGRATION_DIR / "brand" / "icon.png"
    assert icon_path.is_file()
    assert icon_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert "name" in hacs
    assert hacs["render_readme"] is True

    strings = json.loads((INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8"))
    en = json.loads((INTEGRATION_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
    assert strings == en


def test_all_python_modules_parse_cleanly() -> None:
    py_files = sorted(INTEGRATION_DIR.glob("*.py"))
    assert py_files
    for py_file in py_files:
        source = py_file.read_text(encoding="utf-8")
        ast.parse(source, filename=str(py_file))


def test_pure_core_has_no_homeassistant_imports() -> None:
    for module_name in ("models.py", "schedule.py", "engine.py", "const.py"):
        tree = ast.parse((INTEGRATION_DIR / module_name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("homeassistant"), (
                        f"Forbidden homeassistant import in {module_name}: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("homeassistant"), (
                    f"Forbidden homeassistant import in {module_name}: {node.module}"
                )
