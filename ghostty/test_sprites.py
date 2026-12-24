import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ZSH = shutil.which("zsh")
RELOAD_KEY = "⌘⇧," if sys.platform == "darwin" else "ctrl+shift+,"


def zshrc_functions(*names):
    # The functions as zsh/.zshrc defines them: from `name() {` to the `}` in the first column
    text = (REPO / "zsh" / ".zshrc").read_text(encoding="utf-8")
    return "".join(
        re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}\n", text, re.M | re.S).group(0) for name in names
    )


@unittest.skipUnless(ZSH, "zsh is not installed")
class SpritesTest(unittest.TestCase):
    def setUp(self):
        self.make_home()

    def make_home(self):
        # Two themes as ghostty/apply.sh leaves them, and sprites.glsl on Pokémon
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.shaders = self.home / ".config" / "ghostty" / "shaders"
        self.shaders.mkdir(parents=True)
        for name in ("pokemon-gen1", "pokemon-gen2", "miffy-party"):
            (self.shaders / f"{name}.glsl").write_text("// shader\n", encoding="utf-8")
        (self.shaders / "pokemon.glsl").symlink_to("pokemon-gen1.glsl")
        (self.shaders / "miffy.glsl").symlink_to("miffy-party.glsl")
        self.link = self.shaders / "sprites.glsl"
        self.link.symlink_to("pokemon.glsl")

    def environment(self):
        return {"HOME": str(self.home), "PATH": os.environ["PATH"]}

    def zsh(self, script, *args):
        return subprocess.run(
            [ZSH, "-f", "-c", script, "zsh", *args],
            env=self.environment(), capture_output=True, encoding="utf-8", timeout=60,
        )

    def sprites(self, *args):
        return self.zsh(zshrc_functions("_sprites_themes", "sprites") + 'sprites "$@"\n', *args)

    # Equivalence Class: no argument and a link to a theme with shaders — the theme, exit 0
    def test_without_an_argument_it_prints_the_theme(self):
        result = self.sprites()

        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "pokemon\n", ""))

    # Equivalence Class: a theme with shaders — the link points at it, nothing else changes, and the line says how to switch the open windows
    def test_a_theme_points_the_link_at_it(self):
        result = self.sprites("miffy")

        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(
            result.stdout,
            f"New windows show miffy: press {RELOAD_KEY} to reload the config and switch the open ones\n",
        )
        self.assertEqual(os.readlink(self.link), "miffy.glsl")
        self.assertEqual(
            sorted(os.listdir(self.shaders)),
            ["miffy-party.glsl", "miffy.glsl", "pokemon-gen1.glsl", "pokemon-gen2.glsl", "pokemon.glsl",
             "sprites.glsl"],
        )

    # Equivalence Class: no link yet — sprites makes it
    def test_a_missing_link_is_made(self):
        self.link.unlink()

        result = self.sprites("miffy")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.readlink(self.link), "miffy.glsl")

    # Equivalence Class: none — the link points at a file that does not exist, and no file is made for it
    def test_none_turns_the_background_off(self):
        result = self.sprites("none")

        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(
            result.stdout,
            f"New windows show no sprites: press {RELOAD_KEY} to reload the config and switch the open ones\n",
        )
        self.assertEqual(os.readlink(self.link), "none.glsl")
        self.assertFalse(os.path.lexists(self.shaders / "none.glsl"))

    # Equivalence Class: no argument after sprites none — none, exit 0, although none.glsl does not exist
    def test_without_an_argument_none_is_printed(self):
        self.link.unlink()
        self.link.symlink_to("none.glsl")

        result = self.sprites()

        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "none\n", ""))

    # Equivalence Class: no argument and no link — exit 1 with what to run
    def test_without_a_link_it_says_to_run_apply(self):
        self.link.unlink()

        result = self.sprites()

        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (1, "", "sprites: no theme is set: run ghostty/apply.sh\n"),
        )

    # Equivalence Class: a machine where ghostty/apply.sh never ran, without the shaders directory — exit 1 with what to run, and nothing is made
    def test_without_the_shaders_directory_it_says_to_run_apply(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shaders = self.home / ".config" / "ghostty" / "shaders"

        for arguments in ((), ("none",), ("miffy",)):
            with self.subTest(arguments=arguments):
                result = self.sprites(*arguments)

                self.assertEqual(
                    (result.returncode, result.stdout, result.stderr),
                    (1, "", f"sprites: {shaders} does not exist: run ghostty/apply.sh\n"),
                )
        self.assertFalse(os.path.lexists(self.home / ".config"))

    # Equivalence Class: no argument and a link to a theme that lost its shaders — the theme, then exit 1 with what to run
    def test_without_an_argument_a_theme_without_shaders_is_reported(self):
        self.link.unlink()
        self.link.symlink_to("miffy.glsl")
        (self.shaders / "miffy.glsl").unlink()

        result = self.sprites()

        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (1, "miffy\n", f"sprites: no miffy shaders in {self.shaders}: run ghostty/apply.sh\n"),
        )

    # Equivalence Class: a theme whose link is missing or reaches no shader — exit 1, and the link stays
    def test_a_theme_without_shaders_keeps_the_link(self):
        for case, removed in (("missing", "miffy.glsl"), ("dangling", "miffy-party.glsl")):
            with self.subTest(case=case):
                self.make_home()
                (self.shaders / removed).unlink()

                result = self.sprites("miffy")

                self.assertEqual(
                    (result.returncode, result.stdout, result.stderr),
                    (1, "", f"sprites: no miffy shaders in {self.shaders}: run ghostty/apply.sh\n"),
                )
                self.assertEqual(os.readlink(self.link), "pokemon.glsl")

    # Boundary Value: names that would point the link at itself, out of the directory, at a group, or at nothing
    def test_a_name_that_is_not_a_theme_is_refused(self):
        for name in ("sprites", "../shaders/pokemon", "pokemon-gen1", ""):
            with self.subTest(name=name):
                result = self.sprites(name)

                self.assertEqual(
                    (result.returncode, result.stdout, result.stderr), (1, "", f"sprites: {name} is not a theme\n")
                )
                self.assertEqual(os.readlink(self.link), "pokemon.glsl")

        result = self.sprites("unknown")

        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (1, "", f"sprites: no unknown shaders in {self.shaders}: run ghostty/apply.sh\n"),
        )

    # Equivalence Class: a file of the user at the link path — exit 1 with or without an argument, and the file stays
    def test_a_file_at_the_link_path_is_kept(self):
        self.link.unlink()
        self.link.write_text("mine\n", encoding="utf-8")
        message = f"sprites: {self.link} is a file, not a link: move it away, then run sprites again\n"

        for arguments in ((), ("miffy",)):
            with self.subTest(arguments=arguments):
                result = self.sprites(*arguments)

                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", message))
        self.assertFalse(self.link.is_symlink())
        self.assertEqual(self.link.read_text(encoding="utf-8"), "mine\n")

    # Equivalence Class: a directory at the link path, or a link to one — exit 1 with any argument, and nothing moves into it
    def test_a_directory_at_the_link_path_is_kept(self):
        for case in ("a link to a directory", "a directory"):
            with self.subTest(case=case):
                self.make_home()
                self.link.unlink()
                if case == "a directory":
                    self.link.mkdir()
                    directory = self.link
                else:
                    directory = self.shaders / "folder"
                    directory.mkdir()
                    self.link.symlink_to("folder")
                message = f"sprites: {self.link} is a directory: move it away, then run sprites again\n"

                for arguments in ((), ("miffy",), ("none",)):
                    result = self.sprites(*arguments)

                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", message))
                self.assertEqual(os.listdir(directory), [])
                if case == "a directory":
                    self.assertFalse(self.link.is_symlink())
                else:
                    self.assertEqual(os.readlink(self.link), "folder")

    # Boundary Value: two arguments — the usage, exit 2
    def test_two_arguments_print_the_usage(self):
        result = self.sprites("miffy", "pokemon")

        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (2, "", "usage: sprites [theme|none]\n")
        )
        self.assertEqual(os.readlink(self.link), "pokemon.glsl")

    # Equivalence Class: the themes — the links that reach a shader, without a dangling link, a file, a name with a hyphen, and none
    def test_the_themes_are_the_links_that_reach_a_shader(self):
        (self.shaders / "ghost.glsl").symlink_to("ghost-gone.glsl")
        (self.shaders / "notes.glsl").write_text("// not a link\n", encoding="utf-8")
        (self.shaders / "bad-name.glsl").symlink_to("pokemon-gen2.glsl")
        (self.shaders / "none.glsl").symlink_to("pokemon-gen2.glsl")

        result = self.zsh(zshrc_functions("_sprites_themes") + "_sprites_themes\nprint -rl -- $reply\n")

        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout.splitlines(), ["miffy", "pokemon"])

    # Equivalence Class: a window that opens while sprites switches — it finds the link every time
    def test_the_link_never_goes_missing_during_switches(self):
        script = zshrc_functions("_sprites_themes", "sprites") + (
            "for i in {1..300}; do sprites miffy && sprites pokemon || exit 1; done >/dev/null\n"
        )
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                [ZSH, "-f", "-c", script], env=self.environment(), stdout=subprocess.DEVNULL, stderr=errors
            )
            checks = missing = 0
            while process.poll() is None:
                checks += 1
                if not os.path.lexists(self.link):
                    missing += 1
            errors.seek(0)
            stderr = errors.read().decode()

        self.assertEqual((process.returncode, stderr), (0, ""))
        self.assertGreater(checks, 100)
        self.assertEqual(missing, 0)
        self.assertEqual(os.readlink(self.link), "pokemon.glsl")

    def add_pokeball(self):
        for name in ("pokeball-gen1-a", "pokeball-gen1-b"):
            (self.shaders / f"{name}.glsl").write_text("// shader\n", encoding="utf-8")
        (self.shaders / "pokeball.glsl").symlink_to("pokeball-gen1-a.glsl")

    # Equivalence Class: the Poké Ball theme with its link and its shaders — sprites pokeball points the link at it
    def test_pokeball_is_a_theme_once_its_link_reaches_a_shader(self):
        self.add_pokeball()

        result = self.sprites("pokeball")

        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(os.readlink(self.link), "pokeball.glsl")

    # Equivalence Class: a shell that Ghostty starts, with three themes — the link of each theme that has another shader points at that one, the link of a theme with one shader stays, and so does sprites.glsl
    def test_a_new_shell_moves_each_theme_to_another_shader(self):
        self.add_pokeball()

        result = self.zsh(zshrc_functions("_zshrc_ghostty_shaders") + "_zshrc_ghostty_shaders\n")

        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(os.path.basename(os.readlink(self.shaders / "pokemon.glsl")), "pokemon-gen2.glsl")
        self.assertEqual(os.path.basename(os.readlink(self.shaders / "pokeball.glsl")), "pokeball-gen1-b.glsl")
        self.assertEqual(os.readlink(self.shaders / "miffy.glsl"), "miffy-party.glsl")
        self.assertEqual(os.readlink(self.link), "pokemon.glsl")

    def add_miffy3d(self):
        for name in ("miffy3d-miffy", "miffy3d-party"):
            (self.shaders / f"{name}.glsl").write_text("// shader\n", encoding="utf-8")
        (self.shaders / "miffy3d.glsl").symlink_to("miffy3d-miffy.glsl")

    # Equivalence Class: the 3D Miffy theme with two groups, next to the flat Miffy theme with one — a new shell points miffy3d.glsl at its other group and keeps miffy.glsl on the flat shader, however often it runs
    def test_a_new_shell_moves_miffy_in_3d_and_keeps_the_flat_theme_apart(self):
        self.add_miffy3d()
        seen = set()

        for _ in range(8):
            moved = self.zsh(zshrc_functions("_zshrc_ghostty_shaders") + "_zshrc_ghostty_shaders\n")
            seen.add(os.path.basename(os.readlink(self.shaders / "miffy3d.glsl")))

            self.assertEqual((moved.returncode, moved.stdout, moved.stderr), (0, "", ""))
            self.assertEqual(os.readlink(self.shaders / "miffy.glsl"), "miffy-party.glsl")
        self.assertEqual(seen, {"miffy3d-miffy.glsl", "miffy3d-party.glsl"})

    # Equivalence Class: the two Miffy themes — sprites miffy3d and sprites miffy switch between them, and both are in the list of themes
    def test_sprites_switches_between_the_flat_and_the_3d_miffy(self):
        self.add_miffy3d()

        solid = self.sprites("miffy3d")
        to_solid = os.readlink(self.link)
        flat = self.sprites("miffy")
        listed = self.zsh(zshrc_functions("_sprites_themes") + "_sprites_themes; print -l -- $reply\n")

        self.assertEqual((solid.returncode, solid.stderr), (0, ""))
        self.assertIn("New windows show miffy3d", solid.stdout)
        self.assertEqual(to_solid, "miffy3d.glsl")
        self.assertEqual((flat.returncode, flat.stderr), (0, ""))
        self.assertEqual(os.readlink(self.link), "miffy.glsl")
        self.assertEqual(listed.stdout.splitlines(), ["miffy", "miffy3d", "pokemon"])

    def add_zoo(self):
        for name in ("zoo-savanna", "zoo-polar"):
            (self.shaders / f"{name}.glsl").write_text("// shader\n", encoding="utf-8")
        (self.shaders / "zoo.glsl").symlink_to("zoo-savanna.glsl")

    # Equivalence Class: the zoo theme with two areas — a new shell points zoo.glsl at the other area, and sprites zoo points the link at the theme
    def test_the_zoo_is_a_theme_that_a_new_shell_moves_to_another_area(self):
        self.add_zoo()

        moved = self.zsh(zshrc_functions("_zshrc_ghostty_shaders") + "_zshrc_ghostty_shaders\n")
        picked = self.sprites("zoo")

        self.assertEqual((moved.returncode, moved.stdout, moved.stderr), (0, "", ""))
        self.assertEqual(os.path.basename(os.readlink(self.shaders / "zoo.glsl")), "zoo-polar.glsl")
        self.assertEqual((picked.returncode, picked.stderr), (0, ""))
        self.assertEqual(os.readlink(self.link), "zoo.glsl")

    def add_zoo3d(self):
        for name in ("zoo3d-savanna", "zoo3d-polar"):
            (self.shaders / f"{name}.glsl").write_text("// shader\n", encoding="utf-8")
        (self.shaders / "zoo3d.glsl").symlink_to("zoo3d-savanna.glsl")

    # Equivalence Class: the zoo in 3D next to the flat zoo, with the same two areas — a new shell points each link at the other area of its own theme, and sprites zoo3d points the link at the 3D theme
    def test_the_3d_zoo_is_a_theme_that_a_new_shell_moves_to_another_area(self):
        self.add_zoo()
        self.add_zoo3d()

        moved = self.zsh(zshrc_functions("_zshrc_ghostty_shaders") + "_zshrc_ghostty_shaders\n")
        picked = self.sprites("zoo3d")

        self.assertEqual((moved.returncode, moved.stdout, moved.stderr), (0, "", ""))
        self.assertEqual(os.path.basename(os.readlink(self.shaders / "zoo.glsl")), "zoo-polar.glsl")
        self.assertEqual(os.path.basename(os.readlink(self.shaders / "zoo3d.glsl")), "zoo3d-polar.glsl")
        self.assertEqual((picked.returncode, picked.stderr), (0, ""))
        self.assertEqual(os.readlink(self.link), "zoo3d.glsl")


if __name__ == "__main__":
    unittest.main()
