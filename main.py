"""Browser / WebAssembly entry point for ``pygbag .`` (v0.6+)."""
import asyncio
from roozerball.gui_tier4.app import Tier4App


async def main() -> None:
    app = Tier4App(quality="medium")
    await app.mainloop_async()


if __name__ == "__main__":
    asyncio.run(main())
