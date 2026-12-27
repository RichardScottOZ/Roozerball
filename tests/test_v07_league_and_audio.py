"""Tests for v0.7 League / Season Mode and zero-asset procedural audio synthesis."""
import unittest

from roozerball.audio import SoundManager, generate_pcm_samples
from roozerball.league import LeagueManager


class ProceduralAudioTests(unittest.TestCase):
    def test_generate_pcm_samples_produces_non_empty_16bit_stereo_waveforms(self):
        for effect in SoundManager.SUPPORTED_EFFECTS:
            pcm = generate_pcm_samples(effect)
            self.assertEqual(pcm.typecode, "h")
            self.assertGreater(len(pcm), 1000)
            self.assertEqual(len(pcm) % 2, 0)  # stereo pairs
            self.assertGreater(max(abs(x) for x in pcm), 1000)

    def test_muted_sound_manager_is_safe_headless(self):
        mgr = SoundManager(muted=True)
        mgr.play("goal")
        self.assertFalse(mgr.toggle_mute())
        self.assertTrue(mgr.toggle_mute())


class LeagueSeasonTests(unittest.TestCase):
    def test_four_team_compressed_season_and_playoffs_crown_champion(self):
        league = LeagueManager(
            team_names=["Wombats", "Dropbears", "Super-roos", "Platypi"],
            seed=21,
            time_compression=True,
        )
        self.assertEqual(len(league.schedule), 10)  # H10: 10-game season
        regular = league.play_full_regular_season()
        self.assertEqual(len(regular), 20)  # 10 rounds * 2 matches/round

        table = league.standings_table()
        self.assertEqual(len(table), 4)
        for row in table:
            self.assertEqual(row["gp"], 10)

        playoffs = league.play_playoffs()
        self.assertEqual(len(playoffs), 3)  # 2 semifinals + 1 grand final
        self.assertIn(league.champion, ["Wombats", "Dropbears", "Super-roos", "Platypi"])

        prog = league.season.apply_stat_progression()
        self.assertGreater(len(prog), 0)


if __name__ == "__main__":
    unittest.main()
