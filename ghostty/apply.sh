#!/usr/bin/env bash

set -euo pipefail

GHOSTTY_DIR="$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd -P )"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/ghostty"

source "$GHOSTTY_DIR/../sh_utils/index.sh"

main() {
  require_main_checkout "$GHOSTTY_DIR/.." ghostty/apply.sh

  move_legacy_config
  link_config "$GHOSTTY_DIR/config.ghostty" "$CONFIG_DIR/config.ghostty"
  if check_os "$OS_MAC"; then
    link_config "$GHOSTTY_DIR/macos.ghostty" "$CONFIG_DIR/macos.ghostty"
  else
    link_config "$GHOSTTY_DIR/linux.ghostty" "$CONFIG_DIR/linux.ghostty"
  fi
  generate_shaders "Pokémon" pokemon_shader.py
  generate_shaders "Poké Ball" pokeball_shader.py
  generate_shaders "Miffy" miffy_shader.py
  generate_shaders "Miffy 3D" miffy3d_shader.py
  generate_shaders "Zoo" zoo_shader.py
  generate_shaders "Zoo 3D" zoo3d_shader.py
  link_default_sprites
}

generate_shaders() {
  local label="$1" script="$2" status=0

  if ! check_cmd python3; then
    warn "Skipped the $label shaders: python3 is missing, run mise/apply.sh first"
    return 0
  fi
  python3 "$GHOSTTY_DIR/$script" || status=$?
  if [[ $status -ne 0 && $status -ne 3 ]]; then
    warn "Did not generate the $label shaders: fix the error above and run ghostty/apply.sh again"
  fi
}

# config.ghostty loads shaders/sprites.glsl, the link that sprites in
# zsh/.zshrc points at a theme. The first run points it at the Pokémon theme.
# A later run keeps what is there: a link to a theme, also to one without
# shaders or to none.glsl, which does not exist, and a file of the user
link_default_sprites() {
  local shaders_dir="$HOME/.config/ghostty/shaders"

  if [[ ! -L "$shaders_dir/sprites.glsl" && ! -e "$shaders_dir/sprites.glsl" ]]; then
    mkdir -p "$shaders_dir"
    ln -s pokemon.glsl "$shaders_dir/sprites.glsl"
  fi
}

move_legacy_config() {
  local legacy_path="$CONFIG_DIR/config"

  if [[ -e "$legacy_path" || -L "$legacy_path" ]]; then
    mv "$legacy_path" "$legacy_path.bak"
    warn "Moved $legacy_path to $legacy_path.bak: Ghostty loads it next to config.ghostty"
  fi
}

main "$@"
