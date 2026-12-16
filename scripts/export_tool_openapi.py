#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_app(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if not spec or not spec.loader:
        raise RuntimeError(f"Could not load {path}.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module.app


def main() -> None:
    services = [
        (
            "billing_tools_openapi",
            ROOT / "billing-tools/main.py",
            "billing-tools",
            "http://localhost:8091",
        ),
        ("iam_tools_openapi", ROOT / "iam-tools/main.py", "iam-tools", "http://localhost:8090"),
    ]
    for module_name, source, output_directory, server_url in services:
        schema = load_app(module_name, source).openapi()
        schema["servers"] = [{"url": server_url}]
        output = ROOT / output_directory
        (output / "openapi.json").write_text(
            json.dumps(schema, indent=2) + "\n",
            encoding="utf-8",
        )
        (output / "openapi.yaml").write_text(
            yaml.safe_dump(schema, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        print(f"Exported OpenAPI for {output_directory}.")


if __name__ == "__main__":
    main()
