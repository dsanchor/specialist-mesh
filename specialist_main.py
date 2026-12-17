from __future__ import annotations

import asyncio
import os

from agent_framework.foundry import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

from agents import (
    create_billing_agent,
    create_iam_agent,
    create_knowledge_agent,
    create_ticket_agent,
)

FACTORIES = {
    "billing": create_billing_agent,
    "iam": create_iam_agent,
    "ticket": create_ticket_agent,
    "knowledge": create_knowledge_agent,
}


async def main() -> None:
    load_dotenv()
    specialist_kind = os.environ.get("SPECIALIST_KIND", "").strip().lower()
    try:
        factory = FACTORIES[specialist_kind]
    except KeyError as exc:
        choices = ", ".join(sorted(FACTORIES))
        raise RuntimeError(
            f"SPECIALIST_KIND must be one of: {choices}. Received {specialist_kind!r}."
        ) from exc

    credential = DefaultAzureCredential()
    agent = factory(credential)
    try:
        server = ResponsesHostServer(
            agent,
            history_source="agent_managed",
            on_shutdown=agent.close,
        )
        await server.run_async()
    finally:
        await agent.close()
        await asyncio.to_thread(credential.close)


if __name__ == "__main__":
    asyncio.run(main())
