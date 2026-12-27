"""Shared, seedable random-number generator for the Roozerball engine.

Every engine module draws its randomness from the single ``random`` instance
defined here instead of Python's global ``random`` module. This means:

* A match can be replayed exactly by seeding it (``Game(seed=42)`` or
  :func:`seed`).
* GUI code (particles, screen shake, crowd animation) that uses the global
  ``random`` module no longer disturbs the game's dice sequence.

Engine modules import it as ``from roozerball.engine.rng import random`` so
existing ``random.randint(...)`` calls (and ``unittest.mock.patch`` targets
such as ``"roozerball.engine.dice.random.randint"``) keep working unchanged.
"""
from __future__ import annotations

import random as _random_module
from typing import Any, Optional

#: The engine-wide generator. Import this, never the global ``random`` module.
random = _random_module.Random()


def seed(value: Optional[Any] = None) -> None:
    """Re-seed the engine generator (``None`` uses system entropy)."""
    random.seed(value)


def get_state() -> Any:
    """Return the generator state (for save/load or replays)."""
    return random.getstate()


def set_state(state: Any) -> None:
    """Restore a state previously returned by :func:`get_state`."""
    random.setstate(state)
