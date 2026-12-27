"""Zero-asset 8-bit pixel-art sprite generator for Roozerball (v0.8+).

Generates and caches razor-sharp nearest-neighbour pixel-art sprites for
men & women skaters (Bruisers, Speeders), Catchers, and Motorcyclists with:
  * Deterministic gender, skin-tone, and hair/ponytail variety per player name
  * Role-specific 8-bit silhouettes (bruiser shoulder pads, speeder aero visor,
    catcher chest guard & oversized mitt, cyber-chopper motorcycle + rider)
  * 4 animated poses (stride_0, stride_1, brawl, fallen) + left/right facing
  * O(1) dictionary lookup after first render (fast in desktop & pygbag WASM)
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import pygame

ColorRGB = Tuple[int, int, int]
ColorRGBA = Tuple[int, int, int, int]

OUTLINE: ColorRGBA = (14, 18, 28, 255)
BOOT_DARK: ColorRGBA = (34, 38, 48, 255)
CHROME: ColorRGBA = (205, 216, 232, 255)
MITT_LEATHER: ColorRGBA = (168, 102, 42, 255)
HEADLIGHT: ColorRGBA = (255, 246, 155, 255)

SKIN_TONES: Tuple[ColorRGBA, ...] = (
    (246, 205, 176, 255),
    (226, 176, 138, 255),
    (194, 138, 98, 255),
    (143, 94, 64, 255),
    (98, 64, 44, 255),
)

HAIR_COLORS: Tuple[ColorRGBA, ...] = (
    (38, 28, 24, 255),
    (115, 64, 32, 255),
    (218, 176, 68, 255),
    (178, 58, 36, 255),
    (56, 205, 230, 255),
)

TEAM_PALETTES: Dict[str, Tuple[ColorRGBA, ColorRGBA, ColorRGBA]] = {
    # (jersey_main, jersey_dark, trim_accent)
    "home": ((42, 132, 242, 255), (24, 78, 162, 255), (195, 232, 255, 255)),
    "visitor": ((232, 54, 54, 255), (148, 26, 26, 255), (255, 214, 82, 255)),
    "injured": ((108, 116, 132, 255), (68, 74, 88, 255), (165, 175, 192, 255)),
}


def name_traits(name: str) -> Tuple[bool, int, int]:
    """Return deterministic (is_female, skin_idx, hair_idx) from figure *name*."""
    h = 5381
    for ch in name:
        h = ((h << 5) + h + ord(ch)) & 0x7FFFFFFF
    is_female = (h % 2) == 1
    skin_idx = (h // 2) % len(SKIN_TONES)
    hair_idx = (h // 7) % len(HAIR_COLORS)
    return is_female, skin_idx, hair_idx


# ---------------------------------------------------------------------------
# 16x18 Humanoid Skater / Catcher Pixel Grids (facing RIGHT, +X)
# Legend:
#   '.' transparent  'O' outline     'J' jersey       'D' dark jersey
#   'T' trim/pads    'S' skin        'H' hair         'V' visor/eyes
#   'C' chrome/skate 'B' boot/shorts 'M' catcher mitt
# ---------------------------------------------------------------------------

_SKATER_STRIDE_0_MALE: Tuple[str, ...] = (
    ".....OOOOOO.....",
    "....OJJJJJJO....",
    "...OJJTTTTJJO...",
    "...OHSSSSVVJO...",
    "...OHSSSSSSOO...",
    "....OSSSSSSO....",
    "..OOTJJJJJJTOO..",
    ".OTTTJJTTJJTTTO.",
    ".OSSOJJJJJJOSSO.",
    ".OSSOJJDDJJO..O.",
    "..OO.OBBBBO.....",
    "....OBB..BBO....",
    "...OSSO..OSSO...",
    "..OJJJO...OJJJO.",
    "..OBBBO...OBBBO.",
    ".OCCCCO...OCCCCO",
    ".OW..WO...OW..WO",
    "..OOOO.....OOOO.",
)

_SKATER_STRIDE_1_MALE: Tuple[str, ...] = (
    ".....OOOOOO.....",
    "....OJJJJJJO....",
    "...OJJTTTTJJO...",
    "...OHSSSSVVJO...",
    "...OHSSSSSSOO...",
    "....OSSSSSSO....",
    "..OOTJJJJJJTOO..",
    ".OTTTJJTTJJTTTO.",
    ".O..OJJJJJJOSSO.",
    "....OJJDDJJOSSO.",
    ".....OBBBBO..OO.",
    "....OBBOOBBO....",
    "....OSSO.OSSO...",
    "...OJJJO..OJJJO.",
    "...OBBBO..OBBBO.",
    "..OCCCCO..OCCCCO",
    "..OW..WO..OW..WO",
    "...OOOO....OOOO.",
)

_SKATER_STRIDE_0_FEMALE: Tuple[str, ...] = (
    ".....OOOOOO.....",
    "...OOJJJJJJO....",
    "..OHHJJTTTJJO...",
    ".OHHHSSSSVVJO...",
    ".OHH.SSSSSSOO...",
    "..OO.OSSSSSO....",
    "...OTJJJJJJTO...",
    "..OTTJJTTJJTTO..",
    "..OSO.JJJJ.OSO..",
    "..OO..JDDJ..OO..",
    ".....OBBBBO.....",
    "....OBB..BBO....",
    "...OSSO..OSSO...",
    "..OJJJO...OJJJO.",
    "..OBBBO...OBBBO.",
    ".OCCCCO...OCCCCO",
    ".OW..WO...OW..WO",
    "..OOOO.....OOOO.",
)

_SKATER_STRIDE_1_FEMALE: Tuple[str, ...] = (
    ".....OOOOOO.....",
    "...OOJJJJJJO....",
    "..OHHJJTTTJJO...",
    ".OHHHSSSSVVJO...",
    ".OHH.SSSSSSOO...",
    "..OO.OSSSSSO....",
    "...OTJJJJJJTO...",
    "..OTTJJTTJJTTO..",
    "...OO.JJJJ.OSO..",
    "......JDDJ.OSO..",
    ".....OBBBBO.OO..",
    "....OBBOOBBO....",
    "....OSSO.OSSO...",
    "...OJJJO..OJJJO.",
    "...OBBBO..OBBBO.",
    "..OCCCCO..OCCCCO",
    "..OW..WO..OW..WO",
    "...OOOO....OOOO.",
)

_SKATER_BRAWL: Tuple[str, ...] = (
    ".....OOOOOO.....",
    "...OOJJJJJJO....",
    "..OHJJTTTTJJO...",
    "..OHSSSSSVVJO...",
    "...OSSSSSSSOO...",
    "....OSSSSSSO.OO.",
    "..OOTJJJJJJTOSSO",
    ".OTTTJJTTJJTTSSO",
    ".OSSOJJJJJJOOOO.",
    "..OO.JJDDJJO....",
    "....OBBBBBBO....",
    "...OBBO..OBBO...",
    "..OSSO....OSSO..",
    "..OJJJO...OJJJO.",
    "..OBBBO...OBBBO.",
    ".OCCCCO...OCCCCO",
    ".OW..WO...OW..WO",
    "..OOOO.....OOOO.",
)

# 22x16 Retro 8-Bit Motorcycle + Rider (facing RIGHT, +X)
# Extra legend: 'L' headlight, 'W' tyre wheel
_BIKER_FRAME_0: Tuple[str, ...] = (
    "........OOOOO.........",
    "......OOJJJJJO........",
    ".....OHHJJTTVJO.......",
    ".....OHHSSSSVOO.......",
    "......OOJJJJJO..OO....",
    ".......OJJTTJJOOCCO...",
    "......OJJJJJJJJCCLO...",
    "..OOOOOBBBDDDDJJJLO...",
    ".OCCCCBBBBDDDDTTJOO...",
    ".O..OWWWWOCCCCOWWWWO..",
    "....OWCCWO....OWCCWO..",
    "...OWC..CWO..OWC..CWO.",
    "...OWC..CWO..OWC..CWO.",
    "....OWCCWO....OWCCWO..",
    ".....OWWWO.....OWWWO..",
    "......OOO.......OOO...",
)

_BIKER_FRAME_1: Tuple[str, ...] = (
    "........OOOOO.........",
    "......OOJJJJJO........",
    ".....OHHJJTTVJO.......",
    ".....OHHSSSSVOO.......",
    "......OOJJJJJO..OO....",
    ".......OJJTTJJOOCCO...",
    "......OJJJJJJJJCCLO...",
    "..OOOOOBBBDDDDJJJLO...",
    ".OCCCCBBBBDDDDTTJOO...",
    ".O..OWWWWOCCCCOWWWWO..",
    "....OW..WO....OW..WO..",
    "...OWCCCCWO..OWCCCCWO.",
    "...OW.CC.WO..OW.CC.WO.",
    "....OW..WO....OW..WO..",
    ".....OWWWO.....OWWWO..",
    "......OOO.......OOO...",
)


def _customize_grid_for_role(grid: Tuple[str, ...], fig_type: str) -> List[str]:
    """Overlay catcher mitt / chest guard or speeder lean trim onto base grid."""
    rows = [list(r) for r in grid]
    if fig_type == "catcher":
        # Add ribbed chest guard ('B') and oversized catcher's mitt ('M') on leading hand
        for r_idx in (7, 8, 9):
            for c_idx in range(6, 10):
                if rows[r_idx][c_idx] in ("J", "T", "D"):
                    rows[r_idx][c_idx] = "B"
        for r_idx in (7, 8, 9):
            for c_idx in (12, 13, 14):
                if c_idx < len(rows[r_idx]) and rows[r_idx][c_idx] in ("S", "T", "."):
                    rows[r_idx][c_idx] = "M"
    elif fig_type == "speeder":
        # Trim wide bruiser shoulder pads on rows 6-7 for a sleek speeder silhouette
        for r_idx in (6, 7):
            for c_idx in (1, 14):
                if rows[r_idx][c_idx] == "T":
                    rows[r_idx][c_idx] = "."
    return ["".join(r) for r in rows]


class PixelSpriteCache:
    """Builds and caches nearest-neighbour scaled 8-bit character surfaces."""

    def __init__(self) -> None:
        self._cache: Dict[Tuple[str, str, bool, int, int, str, int, bool], pygame.Surface] = {}

    def get_sprite(
        self,
        *,
        name: str,
        fig_type: str,
        team_side: str,
        pose: str,
        pixel_scale: int,
        face_left: bool,
        injured_dim: bool = False,
    ) -> pygame.Surface:
        is_female, skin_idx, hair_idx = name_traits(name)
        pal_key = "injured" if injured_dim else ("home" if team_side == "home" else "visitor")
        scale = max(1, min(6, pixel_scale))
        cache_key = (fig_type, pal_key, is_female, skin_idx, hair_idx, pose, scale, face_left)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        surf = self._render_base(fig_type, pal_key, is_female, skin_idx, hair_idx, pose)
        if pose == "fallen":
            surf = pygame.transform.rotate(surf, 90)
        if face_left:
            surf = pygame.transform.flip(surf, True, False)
        if scale > 1:
            surf = pygame.transform.scale(
                surf, (surf.get_width() * scale, surf.get_height() * scale)
            )
        self._cache[cache_key] = surf
        return surf

    def _render_base(
        self,
        fig_type: str,
        pal_key: str,
        is_female: bool,
        skin_idx: int,
        hair_idx: int,
        pose: str,
    ) -> pygame.Surface:
        jersey, jersey_dark, trim = TEAM_PALETTES[pal_key]
        skin = SKIN_TONES[skin_idx]
        hair = HAIR_COLORS[hair_idx]
        visor: ColorRGBA = (70, 245, 255, 255) if pal_key == "home" else (255, 230, 80, 255)

        if fig_type == "biker":
            raw_grid = list(_BIKER_FRAME_1 if pose == "stride_1" else _BIKER_FRAME_0)
            if not is_female:
                # Trim ponytail pixels 'H' on biker helmet for male riders
                raw_grid = [row.replace("H", ".") for row in raw_grid]
        else:
            if pose == "brawl":
                base = _SKATER_BRAWL
            elif pose == "stride_1":
                base = _SKATER_STRIDE_1_FEMALE if is_female else _SKATER_STRIDE_1_MALE
            else:
                base = _SKATER_STRIDE_0_FEMALE if is_female else _SKATER_STRIDE_0_MALE
            raw_grid = _customize_grid_for_role(base, fig_type)

        h = len(raw_grid)
        w = len(raw_grid[0])
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        surf.fill((0, 0, 0, 0))

        cmap: Dict[str, ColorRGBA] = {
            "O": OUTLINE,
            "J": jersey,
            "D": jersey_dark,
            "T": trim,
            "S": skin,
            "H": hair,
            "V": visor if fig_type in ("speeder", "biker") else OUTLINE,
            "C": CHROME,
            "B": BOOT_DARK,
            "W": OUTLINE,
            "M": MITT_LEATHER,
            "L": HEADLIGHT,
        }

        for y, row in enumerate(raw_grid):
            for x, ch in enumerate(row):
                col = cmap.get(ch)
                if col is not None:
                    surf.set_at((x, y), col)
        return surf
