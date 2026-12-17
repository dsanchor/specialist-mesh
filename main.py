from __future__ import annotations

import asyncio

from agent_framework.foundry import ResponsesHostServer
from dotenv import load_dotenv

from agents import create_mesh_agent


async def main() -> None:
    load_dotenv()
    mesh = create_mesh_agent()
    await mesh.open()
    try:
        server = ResponsesHostServer(
            mesh,
            history_source="agent_managed",
            on_shutdown=mesh.close,
        )
        await server.run_async()
    finally:
        await mesh.close()


if __name__ == "__main__":
    asyncio.run(main())
