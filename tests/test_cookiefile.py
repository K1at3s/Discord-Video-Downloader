import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from media_bot.cookiefile import netscape_jar


class CookieFileTests(unittest.TestCase):
    def test_raw_header_is_not_handed_to_ytdlp(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cookies.txt"
            path.write_text("csrftoken=abc; sessionid=def\n")
            self.assertIsNone(netscape_jar(path))

    def test_netscape_jar_is_kept(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cookies.txt"
            path.write_text("# Netscape HTTP Cookie File\n.threads.com\tTRUE\t/\tTRUE\t0\tsessionid\tx\n")
            self.assertEqual(netscape_jar(path), path)

    def test_missing_file_is_ignored(self):
        self.assertIsNone(netscape_jar(Path("does-not-exist.txt")))
        self.assertIsNone(netscape_jar(None))


if __name__ == "__main__":
    unittest.main()

    def test_cookie_report_and_warning(self):
        from media_bot.cookiefile import cookie_report, cookie_warning
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cookies.txt"
            path.write_text(
                "# Netscape HTTP Cookie File\n"
                "\n"
                "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t0\tcsrf\tabc\n"
                ".instagram.com\tTRUE\t/\tTRUE\tnotanint\tsessionid\tdef\n"
                ".instagram.com\tTRUE\t/\tTRUE\t9999999999\tmid\tghi\n"
            )
            report = cookie_report(path)
            self.assertEqual(report["total"], 3)
            self.assertEqual(report["session"], 2)

            # empty netscape
            empty = Path(folder) / "empty.txt"
            empty.write_text("# Netscape HTTP Cookie File\n# comment\n")
            self.assertEqual(cookie_warning(empty), "COOKIE_FILE boş görünüyor.")
