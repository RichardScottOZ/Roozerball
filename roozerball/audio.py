"""Zero-asset procedural sound synthesiser for Roozerball (v0.7+).

Generates 16-bit PCM stereo waveforms in pure Python (``math`` + ``array``,
no external ``.wav`` files or ``numpy`` needed) and plays them through
``pygame.mixer`` when an audio device is available. Falls back cleanly to a
silent no-op in headless / CI environments.
"""
from __future__ import annotations

import array
import math
from typing import Any, Dict, Iterable

from roozerball.engine import rng

SAMPLE_RATE = 22050


def generate_pcm_samples(effect: str, sample_rate: int = SAMPLE_RATE) -> array.array:
    """Synthesise stereo 16-bit signed PCM samples for *effect*."""
    buf = array.array("h")

    if effect == "cannon_fire":
        dur = 0.32
        n = int(sample_rate * dur)
        for i in range(n):
            t = i / sample_rate
            env = math.exp(-t * 9.5)
            boom = math.sin(2.0 * math.pi * (85.0 - 40.0 * t) * t)
            clang = 0.35 * math.sin(2.0 * math.pi * 420.0 * t) * math.exp(-t * 20.0)
            sample = int(max(-1.0, min(1.0, (boom + clang) * env)) * 22000)
            buf.append(sample)
            buf.append(sample)

    elif effect == "goal":
        dur = 0.55
        n = int(sample_rate * dur)
        for i in range(n):
            t = i / sample_rate
            env = min(1.0, t * 25.0) * math.exp(-t * 2.4)
            # Stadium horn fifth chord (A3 + E4 + A4)
            horn = (
                0.45 * math.sin(2.0 * math.pi * 220.0 * t)
                + 0.35 * math.sin(2.0 * math.pi * 329.63 * t)
                + 0.25 * math.sin(2.0 * math.pi * 440.0 * t)
            )
            sample = int(max(-1.0, min(1.0, horn * env)) * 21000)
            buf.append(sample)
            buf.append(sample)

    elif effect == "penalty":
        dur = 0.28
        n = int(sample_rate * dur)
        for i in range(n):
            t = i / sample_rate
            env = 0.9 if t < 0.22 else max(0.0, (0.28 - t) / 0.06)
            trill = 2650.0 + 180.0 * math.sin(2.0 * math.pi * 38.0 * t)
            whistle = math.sin(2.0 * math.pi * trill * t)
            sample = int(whistle * env * 15000)
            buf.append(sample)
            buf.append(sample)

    elif effect in ("crash", "swoop", "assault", "brawl"):
        dur = 0.16
        n = int(sample_rate * dur)
        # Deterministic pseudo-noise thud so engine RNG is never touched!
        noise_state = 0xACE1
        for i in range(n):
            t = i / sample_rate
            env = math.exp(-t * 22.0)
            noise_state = (1103515245 * noise_state + 12345) & 0x7FFFFFFF
            white = (noise_state / 0x3FFFFFFF) - 1.0
            thud = 0.65 * math.sin(2.0 * math.pi * 115.0 * t) + 0.35 * white
            sample = int(max(-1.0, min(1.0, thud * env)) * 18000)
            buf.append(sample)
            buf.append(sample)

    else:  # ball_fielded / ball_activated chime
        dur = 0.14
        n = int(sample_rate * dur)
        freq = 660.0 if effect == "ball_activated" else 523.25
        for i in range(n):
            t = i / sample_rate
            env = math.exp(-t * 18.0)
            tone = math.sin(2.0 * math.pi * freq * t)
            sample = int(tone * env * 14000)
            buf.append(sample)
            buf.append(sample)

    _ = rng  # Explicitly unused: audio never perturbs engine RNG
    return buf


class SoundManager:
    """Plays procedural sound effects for structured :class:`GameEvent` items."""

    SUPPORTED_EFFECTS = (
        "cannon_fire",
        "goal",
        "penalty",
        "crash",
        "swoop",
        "assault",
        "brawl",
        "ball_fielded",
        "ball_activated",
    )

    def __init__(self, muted: bool = False) -> None:
        self.muted = muted
        self.available = False
        self._sounds: Dict[str, Any] = {}
        self._init_mixer()

    def _init_mixer(self) -> None:
        try:
            import pygame
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=2, buffer=512)
            init_info = pygame.mixer.get_init()
            rate = int(init_info[0]) if init_info else SAMPLE_RATE
            for name in self.SUPPORTED_EFFECTS:
                pcm = generate_pcm_samples(name, sample_rate=rate)
                self._sounds[name] = pygame.mixer.Sound(buffer=pcm.tobytes())
            self.available = True
        except Exception:
            self.available = False

    def toggle_mute(self) -> bool:
        self.muted = not self.muted
        return self.muted

    def play(self, effect: str) -> None:
        if self.muted or not self.available:
            return
        snd = self._sounds.get(effect)
        if snd is not None:
            try:
                snd.play()
            except Exception:
                pass

    def play_for_events(self, events: Iterable[Any]) -> None:
        """Play the highest-priority sound among *events* emitted in a phase."""
        if self.muted or not self.available:
            return
        types = {getattr(e, "type", "") for e in events}
        for priority in (
            "goal",
            "cannon_fire",
            "penalty",
            "crash",
            "swoop",
            "assault",
            "ball_activated",
            "ball_fielded",
            "brawl",
        ):
            if priority in types:
                self.play(priority)
                return
