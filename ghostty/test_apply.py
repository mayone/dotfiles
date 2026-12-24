import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# The bash on the PATH, and the bash 3.2 of macOS where it exists
BASHES = list({
    os.path.realpath(path): path
    for path in (shutil.which("bash"), "/bin/bash")
    if path and os.access(path, os.X_OK)
}.values())


class ApplyTest(unittest.TestCase):
    def make_home(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return self.home / ".config" / "ghostty" / "shaders" / "sprites.glsl"

    def apply(self, bash, generator_exit=0):
        # A copy of the scripts outside a git checkout, so that require_main_checkout lets it run, and a python3
        # that exits at once, so that the generators download nothing
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ghostty = root / "repo" / "ghostty"
        ghostty.mkdir(parents=True)
        for name in ("apply.sh", "config.ghostty", "macos.ghostty", "linux.ghostty"):
            shutil.copy2(REPO / "ghostty" / name, ghostty / name)
        shutil.copytree(REPO / "sh_utils", root / "repo" / "sh_utils")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        python3 = bin_dir / "python3"
        python3.write_text(
            f'#!/bin/sh\nbasename "$1" >>"$HOME/generators.log"\nexit {generator_exit}\n', encoding="utf-8"
        )
        python3.chmod(0o755)
        environment = {key: value for key, value in os.environ.items() if key != "XDG_CONFIG_HOME"}
        environment.update(HOME=str(self.home), PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        return subprocess.run(
            [bash, str(ghostty / "apply.sh")], env=environment, capture_output=True, encoding="utf-8", timeout=120
        )

    # Equivalence Class: a machine without sprites.glsl — the link to the Pokémon theme, next to the shaders
    def test_the_first_run_points_the_link_at_pokemon(self):
        for bash in BASHES:
            with self.subTest(bash=bash):
                link = self.make_home()

                result = self.apply(bash)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.readlink(link), "pokemon.glsl")

    # Equivalence Class: a machine on a theme whose shaders are gone — the link stays as it is
    def test_a_later_run_keeps_the_theme_without_its_shaders(self):
        for bash in BASHES:
            with self.subTest(bash=bash):
                link = self.make_home()
                link.parent.mkdir(parents=True)
                link.symlink_to("miffy.glsl")

                result = self.apply(bash)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.readlink(link), "miffy.glsl")

    # Equivalence Class: a machine after sprites none — the link to none.glsl, which does not exist, stays
    def test_a_later_run_keeps_none(self):
        for bash in BASHES:
            with self.subTest(bash=bash):
                link = self.make_home()
                link.parent.mkdir(parents=True)
                link.symlink_to("none.glsl")

                result = self.apply(bash)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.readlink(link), "none.glsl")

    # Equivalence Class: a file of the user at the link path — it stays
    def test_a_file_at_the_link_path_stays(self):
        for bash in BASHES:
            with self.subTest(bash=bash):
                link = self.make_home()
                link.parent.mkdir(parents=True)
                link.write_text("mine\n", encoding="utf-8")

                result = self.apply(bash)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(link.is_symlink())
                self.assertEqual(link.read_text(encoding="utf-8"), "mine\n")

    # Equivalence Class: generators that fail, as without a network — the link still points at the Pokémon theme
    def test_a_failed_generator_still_gets_the_link(self):
        for bash in BASHES:
            with self.subTest(bash=bash):
                link = self.make_home()

                result = self.apply(bash, generator_exit=1)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.readlink(link), "pokemon.glsl")

    # Equivalence Class: the generators of the six themes, which all succeed or all fail — each runs once: Pokémon, then Poké Ball, then Miffy, then Miffy in 3D, then the zoo, then the zoo in 3D
    def test_every_theme_generator_runs(self):
        for bash in BASHES:
            for generator_exit in (0, 1):
                with self.subTest(bash=bash, generator_exit=generator_exit):
                    self.make_home()

                    result = self.apply(bash, generator_exit=generator_exit)

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        (self.home / "generators.log").read_text(encoding="utf-8").splitlines(),
                        [
                            "pokemon_shader.py", "pokeball_shader.py", "miffy_shader.py", "miffy3d_shader.py",
                            "zoo_shader.py", "zoo3d_shader.py",
                        ],
                    )


if __name__ == "__main__":
    unittest.main()
