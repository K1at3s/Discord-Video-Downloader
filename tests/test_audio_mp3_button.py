"""Audio files on a card show an MP3 button instead of a file tile."""

import unittest
from pathlib import Path
from unittest import mock

import discord

from media_bot import discord_support as B


def _walk(item):
    yield item
    for child in getattr(item, "children", []) or []:
        yield from _walk(child)


class AudioMp3ButtonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.audio = Path("tiktok_audio_123.mp3")
        self.bot = mock.Mock(job_slots=object())

    def _items(self, view):
        return [item for top in view.children for item in _walk(top)]

    def test_audio_becomes_mp3_button_without_file_tile(self) -> None:
        view = B.media_gallery_view(
            "tiktok", [self.audio], None, "https://www.tiktok.com/@a/photo/1",
            owner_id=42, bot=self.bot, audio_as_button=True,
        )
        items = self._items(view)
        self.assertFalse(any(isinstance(i, discord.ui.File) for i in items))
        buttons = [i for i in items if isinstance(i, B._ExtractMp3Button)]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].label, "MP3")
        self.assertEqual(buttons[0].audio_name, self.audio.name)

    def test_default_keeps_file_tile(self) -> None:
        view = B.media_gallery_view(
            "tiktok", [self.audio], None, "https://www.tiktok.com/@a/photo/1",
            owner_id=42, bot=self.bot,
        )
        items = self._items(view)
        self.assertTrue(any(isinstance(i, discord.ui.File) for i in items))
        self.assertFalse(any(isinstance(i, B._ExtractMp3Button) for i in items))


if __name__ == "__main__":
    unittest.main()
