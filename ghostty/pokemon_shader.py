#!/usr/bin/env python3
import sys
from collections.abc import Callable, Sequence

import sprite_shader

COMMIT = "bc761cd4582d5d22072c42bd00f9f18900d464aa"
FOLDERS = ("gen1", "gen2", "gen3", "gen4", "gen5")
ITEM_COMMIT = "97d1af6e69e0ca7b988526c1722d4e7f63ab5790"
POKEMON = sprite_shader.Theme(
    name="pokemon",
    label="Pokémon",
    sprite="Pokémon",
    sprites="Pokémon",
    group="generation",
    source=sprite_shader.Source(
        commit=COMMIT,
        urls=tuple(
            f"https://raw.githubusercontent.com/jakobhoeg/vscode-pokemon/{COMMIT}/media/{folder}"
            "/{name}/default_{kind}_8fps.gif"
            for folder in FOLDERS
        ),
        page=f"https://github.com/jakobhoeg/vscode-pokemon/tree/{COMMIT}/media",
        download=sprite_shader.download,
    ),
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
    return sprite_shader.main(argv, POKEMON, download=download, shown_config=shown_config)


if __name__ == "__main__":
    sys.exit(main())
