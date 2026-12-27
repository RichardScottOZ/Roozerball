"""Tier 4 post-processing effects pipeline (v0.6+).

Software-rendered post-processing for bloom/glow, vignette, screen shake,
and heat distortion — with Low / Medium / High quality presets, cached
surfaces, dt-independent trauma decay, and automatic pygame-ce native blur
acceleration when available.
"""
from __future__ import annotations

import math
import random as _rng
from typing import Optional, Tuple

import pygame

from roozerball.gui_tier4.constants import (
    BLOOM_BLUR_PASSES,
    BLOOM_DOWNSCALE,
    BLOOM_ENABLED,
    BLOOM_INTENSITY,
    BLOOM_THRESHOLD,
    HEAT_DISTORTION_AMPLITUDE,
    HEAT_DISTORTION_ENABLED,
    HEAT_DISTORTION_FREQUENCY,
    HEAT_DISTORTION_RADIUS,
    SHAKE_DECAY,
    VIGNETTE_ENABLED,
    VIGNETTE_RADIUS,
    VIGNETTE_STRENGTH,
)

QUALITY_PRESETS = ("low", "medium", "high")


class ScreenShake:
    """Camera trauma system — applies dt-scaled decaying random offset on impacts."""

    def __init__(self) -> None:
        self._enabled: bool = True
        self._trauma: float = 0.0
        self._offset_x: float = 0.0
        self._offset_y: float = 0.0

    def add_trauma(self, magnitude: float) -> None:
        if not self._enabled:
            return
        self._trauma = min(self._trauma + magnitude, 15.0)

    def update(self, dt_ms: float) -> None:
        if not self._enabled or self._trauma <= 0.1:
            self._trauma = 0.0
            self._offset_x = 0.0
            self._offset_y = 0.0
            return
        self._offset_x = _rng.uniform(-self._trauma, self._trauma)
        self._offset_y = _rng.uniform(-self._trauma, self._trauma)
        frames = max(0.25, dt_ms / 16.667)
        self._trauma *= SHAKE_DECAY ** frames
        if self._trauma < 0.1:
            self._trauma = 0.0
            self._offset_x = 0.0
            self._offset_y = 0.0

    @property
    def offset(self) -> Tuple[float, float]:
        return self._offset_x, self._offset_y

    @property
    def active(self) -> bool:
        return self._trauma > 0.1


class BloomEffect:
    """Software bloom — caches helper surfaces and uses pygame-ce box_blur when available."""

    def __init__(self) -> None:
        self._enabled = BLOOM_ENABLED
        self._cached_dims: Optional[Tuple[int, int, int, int]] = None
        self._threshold_surf: Optional[pygame.Surface] = None
        self._has_box_blur = hasattr(pygame.transform, "box_blur")

    def apply(self, surface: pygame.Surface) -> None:
        if not self._enabled:
            return

        w, h = surface.get_size()
        ds = BLOOM_DOWNSCALE
        small_w = max(1, w // ds)
        small_h = max(1, h // ds)
        dims = (w, h, small_w, small_h)

        if self._cached_dims != dims or self._threshold_surf is None:
            self._cached_dims = dims
            self._threshold_surf = pygame.Surface((small_w, small_h))
            self._threshold_surf.fill((BLOOM_THRESHOLD, BLOOM_THRESHOLD, BLOOM_THRESHOLD))

        small = pygame.transform.smoothscale(surface, (small_w, small_h))
        small.blit(self._threshold_surf, (0, 0), special_flags=pygame.BLEND_RGB_SUB)

        if self._has_box_blur:
            blur = pygame.transform.box_blur(small, max(2, BLOOM_BLUR_PASSES * 2))
        else:
            blur = small
            for _ in range(BLOOM_BLUR_PASSES):
                tiny_w = max(1, blur.get_width() // 2)
                tiny_h = max(1, blur.get_height() // 2)
                blur = pygame.transform.smoothscale(blur, (tiny_w, tiny_h))
                blur = pygame.transform.smoothscale(blur, (small_w, small_h))

        bloom = pygame.transform.smoothscale(blur, (w, h))
        scale = max(0, min(255, int(255 * BLOOM_INTENSITY)))
        bloom.fill((scale, scale, scale), special_flags=pygame.BLEND_RGB_MULT)
        surface.blit(bloom, (0, 0), special_flags=pygame.BLEND_RGB_ADD)


class VignetteEffect:
    """Darkened edges for cinematic framing (cached per window size)."""

    def __init__(self) -> None:
        self._enabled = VIGNETTE_ENABLED
        self._cached: Optional[pygame.Surface] = None
        self._cached_size: Optional[Tuple[int, int]] = None

    def apply(self, surface: pygame.Surface) -> None:
        if not self._enabled:
            return
        w, h = surface.get_size()
        size = (w, h)
        if self._cached is None or self._cached_size != size:
            self._cached = self._generate(w, h)
            self._cached_size = size
        surface.blit(self._cached, (0, 0))

    def _generate(self, w: int, h: int) -> pygame.Surface:
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        cx, cy = w / 2, h / 2
        max_dist = math.sqrt(cx * cx + cy * cy)
        radius_threshold = max_dist * VIGNETTE_RADIUS

        steps = 20
        for i in range(steps):
            frac = (i + 1) / steps
            ring_dist = radius_threshold + (max_dist - radius_threshold) * frac
            alpha = min(255, int(255 * VIGNETTE_STRENGTH * frac * frac))
            if alpha < 2 or int(ring_dist) < 1:
                continue
            ring_surf = pygame.Surface((w, h), pygame.SRCALPHA)
            ring_surf.fill((0, 0, 0, alpha))
            inner_r = int(radius_threshold + (max_dist - radius_threshold) * (i / steps))
            if inner_r > 0:
                pygame.draw.circle(ring_surf, (0, 0, 0, 0), (int(cx), int(cy)), inner_r)
            surf.blit(ring_surf, (0, 0))
        return surf


class HeatDistortion:
    """Zero-allocation bidirectional heat shimmer near the ball."""

    def __init__(self) -> None:
        self._enabled = HEAT_DISTORTION_ENABLED

    def apply(
        self,
        surface: pygame.Surface,
        ball_screen_pos: Optional[Tuple[int, int]],
        time_ms: float,
    ) -> None:
        if not self._enabled or ball_screen_pos is None:
            return

        bx, by = ball_screen_pos
        r = HEAT_DISTORTION_RADIUS
        amp = HEAT_DISTORTION_AMPLITUDE
        freq = HEAT_DISTORTION_FREQUENCY

        w, h = surface.get_size()
        x1 = max(0, bx - r)
        y1 = max(0, by - r)
        x2 = min(w, bx + r)
        y2 = min(h, by + r)
        if x2 <= x1 or y2 <= y1:
            return

        region_w = x2 - x1
        region_h = y2 - y1
        region = surface.subsurface((x1, y1, region_w, region_h)).copy()
        distorted = region.copy()

        # Blit shifted 2px horizontal strips directly (no per-row Surface allocations,
        # and shifts symmetrically both left and right!).
        for row in range(0, region_h, 2):
            abs_y = y1 + row
            dist = abs(abs_y - by)
            if dist > r:
                continue
            falloff = 1.0 - (dist / r)
            shift = int(math.sin(abs_y * 0.12 + time_ms * freq) * amp * falloff)
            if shift == 0:
                continue
            strip_h = min(2, region_h - row)
            if shift > 0:
                src_rect = pygame.Rect(0, row, max(1, region_w - shift), strip_h)
                distorted.blit(region, (shift, row), src_rect)
            else:
                s = min(region_w - 1, -shift)
                src_rect = pygame.Rect(s, row, max(1, region_w - s), strip_h)
                distorted.blit(region, (0, row), src_rect)

        surface.blit(distorted, (x1, y1))


class PostProcessor:
    """Orchestrates post-processing passes with Low / Medium / High quality presets."""

    def __init__(self, quality: str = "high") -> None:
        self.bloom = BloomEffect()
        self.vignette = VignetteEffect()
        self.heat_distortion = HeatDistortion()
        self.screen_shake = ScreenShake()
        self.quality = "high"
        self.set_quality(quality)

    def set_quality(self, preset: str) -> str:
        p = preset.lower()
        if p not in QUALITY_PRESETS:
            p = "high"
        self.quality = p
        if p == "low":
            self.bloom._enabled = False
            self.heat_distortion._enabled = False
            self.vignette._enabled = False
            self.screen_shake._enabled = False
        elif p == "medium":
            self.bloom._enabled = False
            self.heat_distortion._enabled = False
            self.vignette._enabled = VIGNETTE_ENABLED
            self.screen_shake._enabled = True
        else:
            self.bloom._enabled = BLOOM_ENABLED
            self.heat_distortion._enabled = HEAT_DISTORTION_ENABLED
            self.vignette._enabled = VIGNETTE_ENABLED
            self.screen_shake._enabled = True
        return self.quality

    def cycle_quality(self) -> str:
        idx = (QUALITY_PRESETS.index(self.quality) + 1) % len(QUALITY_PRESETS)
        return self.set_quality(QUALITY_PRESETS[idx])

    def update(self, dt_ms: float) -> None:
        self.screen_shake.update(dt_ms)

    def apply(
        self,
        surface: pygame.Surface,
        ball_screen_pos: Optional[Tuple[int, int]] = None,
        time_ms: float = 0.0,
    ) -> None:
        self.bloom.apply(surface)
        self.heat_distortion.apply(surface, ball_screen_pos, time_ms)
        self.vignette.apply(surface)
