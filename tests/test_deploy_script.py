from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("region", "state", "create_fails"),
    [
        ("francecentral", "", False),
        ("", "", False),
        ("francecentral", "Succeeded", False),
        ("francecentral", "Failed", False),
        ("francecentral", "", True),
    ],
)
def test_container_apps_region_and_environment_state(tmp_path, region, state, create_fails):
    calls_file = tmp_path / "calls.jsonl"
    fake_cli = tmp_path / "cli"
    fake_cli.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
tool = Path(sys.argv[0]).name
with open(os.environ["CALLS_FILE"], "a") as calls:
    calls.write(json.dumps([tool, *args]) + "\\n")
if tool == "az":
    if args[:2] == ["containerapp", "up"] and "--output" in args:
        print("Argument --output is not allowed for 'az containerapp up'", file=sys.stderr)
        sys.exit(1)
    if args[:3] == ["containerapp", "env", "show"]:
        state = os.environ["ENV_STATE"]
        print(state)
        sys.exit(0 if state else 1)
    if args[:3] == ["containerapp", "env", "create"] and os.environ["CREATE_FAILS"] == "1":
        print("ManagedEnvironmentCapacityHeavyUsageError", file=sys.stderr)
        sys.exit(1)
    if args[:2] == ["containerapp", "show"]:
        print("tools.example.com")
if tool == "azd":
    if args[:2] == ["env", "get-value"]:
        print("https://foundry.example.com/api/projects/test")
    if args[:2] == ["ai", "connection"]:
        sys.exit(23)
"""
    )
    fake_cli.chmod(0o755)
    for tool in ("az", "azd", "curl"):
        (tmp_path / tool).symlink_to(fake_cli)
    config = tmp_path / "deployment.env"
    config.write_text(
        "\n".join(
            [
                "AZD_ENV_NAME=test",
                "AZURE_SUBSCRIPTION_ID=test-subscription",
                "AZURE_LOCATION=swedencentral",
                f"TOOLS_AZURE_LOCATION={region}",
                "TOOLS_CONTAINERAPPS_ENV=test-tools",
                "AZURE_RESOURCE_GROUP=test-group",
                "GITHUB_PAT=test-token",
                "AZURE_SEARCH_ENDPOINT=https://search.example.com",
                "AZURE_SEARCH_INDEX_NAME=test-index",
                "AZURE_SEARCH_ADMIN_KEY=test-key",
                "AZURE_AI_ACCOUNT_NAME=test-account",
                "AZURE_AI_PROJECT_NAME=test-project",
                "FOUNDRY_PROJECT_ENDPOINT=",
                "TOOL_API_KEY=test-tool-key",
            ]
        )
    )
    result = subprocess.run(
        [
            "bash",
            str(ROOT / "deploy-azure.sh"),
            "--env-file",
            str(config),
            "--skip-provision",
            "--skip-ingestion",
        ],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "CALLS_FILE": str(calls_file),
            "ENV_STATE": state,
            "CREATE_FAILS": "1" if create_fails else "0",
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    calls = [json.loads(line) for line in calls_file.read_text().splitlines()]
    creates = [call for call in calls if call[:4] == ["az", "containerapp", "env", "create"]]
    apps = [call for call in calls if call[:3] == ["az", "containerapp", "up"]]
    assert ["azd", "env", "set", "AZURE_LOCATION", "swedencentral"] in calls
    assert not any(call[:2] == ["azd", "provision"] for call in calls)
    assert not any("delete" in call for call in calls)
    if state == "Failed":
        assert result.returncode == 1
        assert "state 'Failed'" in result.stderr
        assert not creates
        assert not apps
    elif create_fails:
        assert result.returncode == 1
        assert "TOOLS_AZURE_LOCATION" in result.stderr
        assert not apps
    else:
        assert result.returncode == 23  # Stop before real Foundry connections.
        assert len(apps) == 2
        assert bool(creates) == (not state)
        for call in creates + apps:
            assert call[call.index("--location") + 1] == (region or "swedencentral")
        if creates:
            assert creates[0][creates[0].index("--logs-destination") + 1] == "log-analytics"
