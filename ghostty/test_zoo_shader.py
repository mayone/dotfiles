import contextlib
import io
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import sprite_shader
import zoo_shader
from test_sprite_shader import RED, sprite_gif

SPRITES = f"https://raw.githubusercontent.com/mayone/zoo-sprites/{zoo_shader.COMMIT}/sprites"
ANIMALS_COMMIT = "0a9c1a077c54653e361f1aeedc93386f331ba6be"
ANIMALS = {
    "lion", "zebra", "giraffe", "elephant", "hippo", "penguin", "polar_bear", "seal",
    "bear", "panda", "fox", "bunny", "monkey", "crocodile", "capybara", "flamingo", "peacock",
    "kangaroo", "owl", "santa", "bird", "butterfly",
}
FLYERS = {"owl", "santa", "bird", "butterfly"}


class ZooThemeTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.directory / "zoo.toml"
        self.config.write_text('[home]\nwalk = ["lion"]\n', encoding="utf-8")
        self.out = self.directory / "shaders"
        self.arguments = [
            "--config", str(self.config), "--out-dir", str(self.out), "--cache-dir", str(self.directory / "cache"),
        ]

    def run_main(self, download):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = zoo_shader.main(self.arguments, download=download, shown_config=lambda: None)
        return code, stdout.getvalue(), stderr.getvalue()

    # Equivalence Class: the theme of the entry point — the zoo words and the zoo-sprites source over HTTPS at a full commit SHA
    def test_theme_is_the_pinned_zoo_source(self):
        theme = zoo_shader.ZOO

        self.assertEqual(
            (theme.name, theme.label, theme.sprite, theme.sprites, theme.group),
            ("zoo", "Zoo", "animal", "animals", "area"),
        )
        self.assertRegex(zoo_shader.COMMIT, r"\A[0-9a-f]{40}\Z")
        self.assertEqual(theme.source.commit, zoo_shader.COMMIT)
        self.assertEqual(theme.source.urls, (f"{SPRITES}/{{name}}/{{kind}}.gif",))
        self.assertEqual(
            theme.source.page, f"https://github.com/mayone/zoo-sprites/tree/{zoo_shader.COMMIT}/sprites"
        )
        self.assertIs(theme.source.download, sprite_shader.download)

    # Equivalence Class: the pinned commit — the one whose sprites/ holds the names of ANIMALS, so a new commit means reading its names again
    def test_animals_are_the_names_at_the_pinned_commit(self):
        self.assertEqual(zoo_shader.COMMIT, ANIMALS_COMMIT)

    # Equivalence Class: the zoo.toml of this repository — the five areas in order, each with its walk and fly lists, the settings of pokemon.toml, and only names that the sprite repository has
    def test_repository_config_loads(self):
        config = sprite_shader.load_config(Path(__file__).with_name("zoo.toml"), zoo_shader.ZOO)

        self.assertEqual(
            {area.name: (area.walk, area.fly) for area in config.generations},
            {
                "savanna": (("lion", "zebra", "giraffe", "elephant", "hippo"), ("bird",)),
                "polar": (("penguin", "polar_bear", "seal"), ("bird", "santa")),
                "forest": (("bear", "fox", "bunny", "panda"), ("butterfly", "owl")),
                "jungle": (("monkey", "crocodile", "capybara", "flamingo", "peacock"), ("butterfly",)),
                "outback": (("kangaroo",), ("bird",)),
            },
        )
        self.assertEqual(
            [area.name for area in config.generations], ["savanna", "polar", "forest", "jungle", "outback"]
        )
        self.assertEqual(
            (config.scale, config.opacity, config.contrast, config.speed, config.segment),
            (3.0, 0.6, 3.0, 24.0, 24.0),
        )
        for area in config.generations:
            with self.subTest(area=area.name):
                self.assertLessEqual(set(area.walk + area.fly), ANIMALS)

    # Equivalence Class: the areas of the zoo.toml of this repository — no flyer of the sprite repository in a walk list, and only flyers in a fly list
    def test_flyers_fly_and_walkers_walk(self):
        config = sprite_shader.load_config(Path(__file__).with_name("zoo.toml"), zoo_shader.ZOO)

        for area in config.generations:
            with self.subTest(area=area.name):
                self.assertFalse(set(area.walk) & FLYERS)
                self.assertLessEqual(set(area.fly), FLYERS)

    # Equivalence Class: the areas of the zoo.toml of this repository — each animal at most once in the walk and fly lists of an area
    def test_no_area_repeats_an_animal(self):
        config = sprite_shader.load_config(Path(__file__).with_name("zoo.toml"), zoo_shader.ZOO)

        for area in config.generations:
            with self.subTest(area=area.name):
                counts = Counter(area.walk + area.fly)
                self.assertEqual([name for name, count in counts.items() if count > 1], [])

    # Equivalence Class: the entry point with a config whose sprites the source has — exit 0, a shader for the area, the zoo.glsl link, and the success line
    def test_entry_point_writes_the_zoo_shaders(self):
        files = {
            f"{SPRITES}/lion/walk.gif": sprite_gif(8, {0: 1}, [RED]),
            f"{SPRITES}/lion/idle.gif": sprite_gif(8, {1: 1}, [RED]),
        }

        code, stdout, _ = self.run_main(files.get)

        self.assertEqual(code, 0)
        self.assertTrue((self.out / "zoo-home.glsl").is_file())
        self.assertTrue((self.out / "zoo.glsl").is_symlink())
        self.assertIn("Wrote 1 Zoo shaders to", stdout)

    # Equivalence Class: a name that the pinned commit lacks — exit 1, the name and the page of the names, nothing written
    def test_a_name_the_commit_lacks_is_reported(self):
        code, _, stderr = self.run_main(lambda url: None)

        self.assertEqual(code, 1)
        self.assertIn("lion: not in the sprite source", stderr)
        self.assertIn(zoo_shader.ZOO.source.page, stderr)
        self.assertFalse(self.out.exists())

    # Equivalence Class: no network — exit 1, one line that says what could not be downloaded, nothing written
    def test_entry_point_fails_without_the_network(self):
        def offline(url):
            raise sprite_shader.ShaderError(f"cannot download {url}: Network is unreachable")

        code, _, stderr = self.run_main(offline)

        self.assertEqual(code, 1)
        self.assertTrue(stderr.startswith("zoo_shader: cannot download "))
        self.assertEqual(stderr.count("\n"), 1)
        self.assertFalse(self.out.exists())

    # Equivalence Class: a config that names a repository or a commit, as miffy.toml does — refused, because the script pins the source
    def test_a_repository_or_commit_key_in_the_config_is_refused(self):
        for key, value in (("repository", "someone/sprites"), ("commit", "a" * 40)):
            with self.subTest(key=key):
                self.config.write_text(f'{key} = "{value}"\n[home]\nwalk = ["lion"]\n', encoding="utf-8")

                code, _, stderr = self.run_main(lambda url: None)

                self.assertEqual(code, 1)
                self.assertIn(f"unknown setting '{key}'", stderr)


if __name__ == "__main__":
    unittest.main()
