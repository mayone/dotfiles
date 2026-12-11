#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import sprite_shader

# The Miffy theme in 3D: the groups and the commit of ghostty/miffy.toml, with
# the sprites of the sprites3d directory. A character with depth has a walk
# for each direction there, and a character without it has its flat sprite.
# The sprites3d-shaded directory has the same sprites with a shade on such a
# character and its shadow on the ground: a light theme shows those
MIFFY_3D = sprite_shader.Theme(
    name="miffy3d",
    label="Miffy 3D",
    sprite="character",
    sprites="characters",
    group="group",
    source=None,
    directory="sprites3d",
    shaded_directory="sprites3d-shaded",
    config="miffy",
)


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = sprite_shader.read_ghostty_config,
) -> int:
    return sprite_shader.main(argv, MIFFY_3D, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
