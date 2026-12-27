# /// script
# dependencies = [
#   "pygame-ce",
# ]
# ///
import asyncio
import pygame  # noqa: F401 - top-level import tells pygbag to preload the WASM pygame wheel


async def main() -> None:
    from roozerball.gui_tier4.app import Tier4App
    app = Tier4App(quality="medium")
    await app.mainloop_async()


asyncio.run(main())
