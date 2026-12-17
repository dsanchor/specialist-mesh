from pathlib import Path

import pytest
import yaml

MANIFEST_PATH = Path(__file__).parents[1] / "azure.yaml"


@pytest.mark.parametrize(
    ("toolbox_name", "connection_id", "server_label", "url"),
    [
        (
            "billing-toolbox",
            "billing-api-connection",
            "billing",
            "${BILLING_TOOLS_URL}/mcp",
        ),
        (
            "iam-toolbox",
            "iam-api-connection",
            "iam",
            "${IAM_TOOLS_URL}/mcp",
        ),
    ],
)
def test_toolbox_uses_authenticated_mcp_service(
    toolbox_name: str,
    connection_id: str,
    server_label: str,
    url: str,
) -> None:
    manifest = yaml.safe_load(MANIFEST_PATH.read_text())
    tool = manifest["services"][toolbox_name]["tools"][0]

    assert tool == {
        "type": "mcp",
        "name": server_label,
        "server_label": server_label,
        "server_url": url,
        "project_connection_id": connection_id,
        "require_approval": "never",
    }
