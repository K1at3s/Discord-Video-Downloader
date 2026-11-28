import unittest

from media_bot.cooldowns import Cooldowns


class CooldownsTests(unittest.TestCase):
    def test_allow_and_cooldown(self):
        cd = Cooldowns(seconds=10)
        self.assertTrue(cd.allow(1, now=100))
        self.assertFalse(cd.allow(1, now=105))
        self.assertTrue(cd.allow(1, now=111))
        self.assertTrue(cd.allow(2, now=105))

    def test_disabled(self):
        self.assertTrue(Cooldowns(seconds=0).allow(1))
        self.assertTrue(Cooldowns(seconds=5).allow(0))

    def test_prune_when_over_max_after_cutoff(self):
        cd = Cooldowns(seconds=10, max_entries=2)
        # add 3 recent entries - cutoff won't remove them, so manual prune kicks in
        self.assertTrue(cd.allow(1, now=100))
        self.assertTrue(cd.allow(2, now=100))
        self.assertTrue(cd.allow(3, now=100))
        self.assertLessEqual(len(cd._seen), 2)

    def test_clear(self):
        cd = Cooldowns(seconds=10)
        cd.allow(1, now=100)
        cd.clear()
        self.assertEqual(cd._seen, {})
