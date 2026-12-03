#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import pokemon_shader
import sprite_shader

ITEM_COMMIT = "97d1af6e69e0ca7b988526c1722d4e7f63ab5790"
POKEBALL = sprite_shader.Theme(
    name="pokeball",
    label="Poké Ball",
    sprite="Pokémon",
    sprites="Pokémon",
    group="group",
    source=pokemon_shader.POKEMON.source,
    balls=sprite_shader.Source(
        commit=ITEM_COMMIT,
        urls=(f"https://raw.githubusercontent.com/PokeAPI/sprites/{ITEM_COMMIT}/sprites/items/{{name}}.png",),
        page=f"https://api.github.com/repos/PokeAPI/sprites/git/trees/{ITEM_COMMIT}:sprites/items",
        download=sprite_shader.download,
    ),
)


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = sprite_shader.read_ghostty_config,
) -> int:
    return sprite_shader.main(argv, POKEBALL, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
