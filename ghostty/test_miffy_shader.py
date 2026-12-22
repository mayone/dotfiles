import contextlib
import io
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import miffy_shader
import sprite_shader
from test_sprite_shader import RED, sprite_gif

SPRITE_NAMES = {"miffy", "miffy_blue", "miffy_yellow", "miffy_green", "melanie", "bird", "butterfly", "bunny"}
SHA = "a" * 40


def sprite_url(name, kind):
    return f"https://api.github.com/repos/someone/sprites/contents/sprites/{name}/{kind}.gif?ref={SHA}"


class MiffyThemeTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.directory / "miffy.toml"
        self.config.write_text(
            f'repository = "someone/sprites"\ncommit = "{SHA}"\n[home]\nwalk = ["bunny"]\n', encoding="utf-8"
        )
        self.out = self.directory / "shaders"
        self.arguments = [
            "--config", str(self.config), "--out-dir", str(self.out), "--cache-dir", str(self.directory / "cache"),
        ]

    # Equivalence Class: the theme of the entry point — the Miffy words, and no fixed source, so the config names the repository
    def test_theme_reads_its_source_from_the_config(self):
        theme = miffy_shader.MIFFY

        self.assertEqual(
            (theme.name, theme.label, theme.sprite, theme.sprites, theme.group),
            ("miffy", "Miffy", "character", "characters", "group"),
        )
        self.assertIsNone(theme.source)

    # Equivalence Class: the miffy.toml of this repository — the sprite repository at a full commit, three groups, the settings of pokemon.toml, and only names that the sprite repository has
    def test_repository_config_loads(self):
        config = sprite_shader.load_config(Path(__file__).with_name("miffy.toml"), miffy_shader.MIFFY)

        self.assertEqual(config.repository, "mayone/miffy-sprites")
        self.assertRegex(config.commit, r"\A[0-9a-f]{40}\Z")
        self.assertEqual(tuple(group.name for group in config.generations), ("miffy", "friends", "party"))
        self.assertEqual(
            (config.scale, config.opacity, config.contrast, config.speed, config.segment),
            (3.0, 0.6, 3.0, 24.0, 24.0),
        )
        for group in config.generations:
            with self.subTest(group=group.name):
                self.assertLessEqual(set(group.walk + group.fly), SPRITE_NAMES)

    # Equivalence Class: the groups of the miffy.toml of this repository — each character at most once in the walk and fly lists of a group
    def test_no_group_repeats_a_character(self):
        config = sprite_shader.load_config(Path(__file__).with_name("miffy.toml"), miffy_shader.MIFFY)

        for group in config.generations:
            with self.subTest(group=group.name):
                counts = Counter(group.walk + group.fly)
                self.assertEqual([name for name, count in counts.items() if count > 1], [])

    # Equivalence Class: the entry point with a config whose sprites the download has — exit 0, a shader for the group, the miffy.glsl link, and the success line
    def test_entry_point_writes_the_miffy_shaders(self):
        files = {
            sprite_url("bunny", "walk"): sprite_gif(8, {0: 1}, [RED]),
            sprite_url("bunny", "idle"): sprite_gif(8, {1: 1}, [RED]),
        }
        stdout = io.StringIO()

        with contextlib.redirect_stdout(stdout):
            code = miffy_shader.main(self.arguments, download=files.get, shown_config=lambda: None)

        self.assertEqual(code, 0)
        self.assertTrue((self.out / "miffy-home.glsl").is_file())
        self.assertTrue((self.out / "miffy.glsl").is_symlink())
        self.assertIn("Wrote 1 Miffy shaders to", stdout.getvalue())

    # Equivalence Class: the entry point with a source that this machine cannot use — exit 3 and nothing written
    def test_entry_point_skips_an_unavailable_source(self):
        def unavailable(url):
            raise sprite_shader.SourceUnavailable("gh is not on the PATH")

        with contextlib.redirect_stdout(io.StringIO()):
            code = miffy_shader.main(self.arguments, download=unavailable, shown_config=lambda: None)

        self.assertEqual(code, 3)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
