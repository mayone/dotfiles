#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import sprite_shader

COMMIT = "c7598129a48a2188cec8f97e75c6bd62f66ce778"
REPOSITORY = "mayone/zoo-sprites"
ZOO = sprite_shader.Theme(
    name="zoo",
    label="Zoo",
    sprite="animal",
    sprites="animals",
    group="area",
    source=sprite_shader.Source(
        commit=COMMIT,
        urls=(f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/sprites/{{name}}/{{kind}}.gif",),
        page=f"https://github.com/{REPOSITORY}/tree/{COMMIT}/sprites",
        download=sprite_shader.download,
    ),
)


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = sprite_shader.read_ghostty_config,
) -> int:
    return sprite_shader.main(argv, ZOO, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
