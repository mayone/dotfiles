import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import pokemon_shader
import sprite_shader
from test_sprite_shader import RED, icon_png, sprite_gif

COMMIT = "bc761cd4582d5d22072c42bd00f9f18900d464aa"
MEDIA = f"https://raw.githubusercontent.com/jakobhoeg/vscode-pokemon/{COMMIT}/media"
ITEM_COMMIT = "97d1af6e69e0ca7b988526c1722d4e7f63ab5790"


class PokemonThemeTest(unittest.TestCase):
    # Equivalence Class: the theme of the entry point — the Pokémon words and the pinned vscode-pokemon source, gen1 to gen5 in order
    def test_theme_is_the_pinned_source(self):
        theme = pokemon_shader.POKEMON

        self.assertEqual(
            (theme.name, theme.label, theme.sprite, theme.sprites, theme.group),
            ("pokemon", "Pokémon", "Pokémon", "Pokémon", "generation"),
        )
        self.assertEqual(theme.source.commit, COMMIT)
        self.assertEqual(
            theme.source.urls,
            (
                f"{MEDIA}/gen1/{{name}}/default_{{kind}}_8fps.gif",
                f"{MEDIA}/gen2/{{name}}/default_{{kind}}_8fps.gif",
                f"{MEDIA}/gen3/{{name}}/default_{{kind}}_8fps.gif",
                f"{MEDIA}/gen4/{{name}}/default_{{kind}}_8fps.gif",
                f"{MEDIA}/gen5/{{name}}/default_{{kind}}_8fps.gif",
            ),
        )
        self.assertEqual(theme.source.page, f"https://github.com/jakobhoeg/vscode-pokemon/tree/{COMMIT}/media")
        self.assertIs(theme.source.download, sprite_shader.download)

    # Equivalence Class: the balls of the theme — the item icons of the pinned PokeAPI/sprites commit
    def test_balls_are_the_pinned_item_icons(self):
        balls = pokemon_shader.POKEMON.balls

        self.assertEqual(balls.commit, ITEM_COMMIT)
        self.assertEqual(
            balls.urls,
            (f"https://raw.githubusercontent.com/PokeAPI/sprites/{ITEM_COMMIT}/sprites/items/{{name}}.png",),
        )
        self.assertEqual(
            balls.page, f"https://api.github.com/repos/PokeAPI/sprites/git/trees/{ITEM_COMMIT}:sprites/items"
        )
        self.assertIs(balls.download, sprite_shader.download)

    # Equivalence Class: the pokemon.toml of this repository — loads with at least one generation
    def test_repository_config_loads(self):
        config = sprite_shader.load_config(Path(__file__).with_name("pokemon.toml"), pokemon_shader.POKEMON)

        self.assertTrue(config.generations)

    # Equivalence Class: the entry point with a config whose sprites the source has — exit 0, a shader for the generation, and the pokemon.glsl link
    def test_entry_point_writes_the_pokemon_shaders(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = directory / "pokemon.toml"
        config.write_text('[kanto]\nwalk = ["pikachu"]\n', encoding="utf-8")
        files = {
            f"{MEDIA}/gen1/pikachu/default_walk_8fps.gif": sprite_gif(8, {0: 1}, [RED]),
            f"{MEDIA}/gen1/pikachu/default_idle_8fps.gif": sprite_gif(8, {1: 1}, [RED]),
        }

        with contextlib.redirect_stdout(io.StringIO()):
            code = pokemon_shader.main(
                ["--config", str(config), "--out-dir", str(directory / "shaders"), "--cache-dir", str(directory / "cache")],
                download=files.get,
                shown_config=lambda: None,
            )

        self.assertEqual(code, 0)
        self.assertTrue((directory / "shaders" / "pokemon-kanto.glsl").is_file())
        self.assertTrue((directory / "shaders" / "pokemon.glsl").is_symlink())

    # Equivalence Class: the entry point with a ball of the item source — exit 0, the ball in the shader, its icon in the ball cache
    def test_entry_point_draws_the_balls_of_the_config(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = directory / "pokemon.toml"
        config.write_text('balls = ["poke-ball"]\n[kanto]\nwalk = ["pikachu"]\n', encoding="utf-8")
        items = f"https://raw.githubusercontent.com/PokeAPI/sprites/{ITEM_COMMIT}/sprites/items"
        files = {
            f"{MEDIA}/gen1/pikachu/default_walk_8fps.gif": sprite_gif(8, {0: 1}, [RED]),
            f"{MEDIA}/gen1/pikachu/default_idle_8fps.gif": sprite_gif(8, {1: 1}, [RED]),
            f"{items}/poke-ball.png": icon_png(4, 4, {(1, 1): 1}, [RED]),
        }

        with contextlib.redirect_stdout(io.StringIO()):
            code = pokemon_shader.main(
                [
                    "--config", str(config),
                    "--out-dir", str(directory / "shaders"),
                    "--cache-dir", str(directory / "cache"),
                    "--ball-cache-dir", str(directory / "balls"),
                ],
                download=files.get,
                shown_config=lambda: None,
            )

        self.assertEqual(code, 0)
        self.assertIn("const int BALLS = 1;", (directory / "shaders" / "pokemon-kanto.glsl").read_text())
        self.assertTrue((directory / "balls" / "poke-ball.png").is_file())


if __name__ == "__main__":
    unittest.main()
