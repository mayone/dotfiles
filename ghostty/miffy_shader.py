#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import sprite_shader

MIFFY = sprite_shader.Theme(
    name="miffy",
    label="Miffy",
    sprite="character",
    sprites="characters",
    group="group",
    source=None,
)


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = sprite_shader.read_ghostty_config,
) -> int:
    return sprite_shader.main(argv, MIFFY, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
