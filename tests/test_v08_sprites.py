"""Tests for v0.8 8-bit pixel-art character & motorcycle sprite generator."""
import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

try:
    import pygame
    from roozerball.gui_tier4.sprites import PixelSpriteCache, name_traits
except ImportError:
    pygame = None  # type: ignore[assignment]


@unittest.skipIf(pygame is None, "pygame-ce not installed")
class PixelSpriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        pygame.init()

    def test_name_traits_deterministic_and_varied(self) -> None:
        names = [f"Wombats Bruiser {i}" for i in range(1, 7)] + [f"Wombats Speeder {i}" for i in range(1, 5)]
        traits = [name_traits(n) for n in names]
        self.assertEqual(traits[0], name_traits(names[0]))
        genders = {t[0] for t in traits}
        self.assertEqual(genders, {True, False})

    def test_sprite_cache_renders_all_roles_poses_and_facings(self) -> None:
        cache = PixelSpriteCache()
        for ftype in ("bruiser", "speeder", "catcher", "biker"):
            for pose in ("stride_0", "stride_1", "brawl", "fallen"):
                for face_left in (False, True):
                    s1 = cache.get_sprite(
                        name=f"Home {ftype} 1",
                        fig_type=ftype,
                        team_side="home",
                        pose=pose,
                        pixel_scale=2,
                        face_left=face_left,
                    )
                    s2 = cache.get_sprite(
                        name=f"Home {ftype} 1",
                        fig_type=ftype,
                        team_side="home",
                        pose=pose,
                        pixel_scale=2,
                        face_left=face_left,
                    )
                    self.assertIs(s1, s2)
                    self.assertGreaterEqual(s1.get_width(), 30)
                    self.assertGreaterEqual(s1.get_height(), 30)


if __name__ == "__main__":
    unittest.main()
