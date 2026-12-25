#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import sprite_shader
from zoo_shader import COMMIT, REPOSITORY

FILES = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}"
ZOO_3D = sprite_shader.Theme(
    name="zoo3d",
    label="Zoo 3D",
    sprite="animal",
    sprites="animals",
    group="area",
    source=sprite_shader.Source(
        commit=COMMIT,
        urls=(f"{FILES}/sprites3d/{{name}}/{{kind}}.gif",),
        page=f"https://github.com/{REPOSITORY}/tree/{COMMIT}/sprites3d",
        download=sprite_shader.download,
        shaded_urls=(f"{FILES}/sprites3d-shaded/{{name}}/{{kind}}.gif",),
    ),
    config="zoo",
)


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = sprite_shader.read_ghostty_config,
) -> int:
    return sprite_shader.main(argv, ZOO_3D, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
