#!/usr/bin/env bash
#
# Update.

# Use ${BASH_SOURCE[0]} if script is not executed by source, else use $0
SOURCE="${BASH_SOURCE[0]:-$0}"
DIR_PATH="$( cd -- "$( dirname -- "$SOURCE" )" >/dev/null 2>&1 && pwd -P )"
# sh_utils/index.sh overwrites DIR_PATH, so keep the repo root separately
ROOT_PATH="$DIR_PATH"

source $DIR_PATH/sh_utils/index.sh

# Variables
ZINIT_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}/zinit/zinit.git"
TPM_HOME="${HOME}/.tmux/plugins/tpm"
FZF_HOME="${HOME}/.fzf"

main() {
  update_pkgmanager
  update_mise

  update_gcloud_cli

  update_rust
  # update_pip
  update_zinit
  update_fzf
  update_tmux_plugins
}

update_pkgmanager() {
  info "Update packages"
  if check_os $OS_MAC; then
    if ! check_cmd brew; then
      info "No brew for update"
      return
    fi

    # Update Homebrew
    brew update
    # Update packages
    brew upgrade
    # Remove old versions and cached downloads to reclaim disk space
    info "Cleanup Homebrew"
    brew cleanup
    brew autoremove
    # List outdated packages for manual upgrade
    warn "Outdated packages"
    brew outdated --greedy
  elif check_nixos; then
    # Update the nixos channel and rebuild
    "$ROOT_PATH/nix/apply.sh" --upgrade
  elif check_os $OS_LINUX; then
    sudo apt update
    # Update packages
    sudo apt upgrade
    # Remove unused packages and clear the apt cache to reclaim disk space
    info "Cleanup apt"
    sudo apt autoremove
    sudo apt clean
  fi
}

update_mise() {
  if ! check_cmd mise; then
    info "No mise for update"
    return
  fi

  if [[ "$(command -v mise)" == "$HOME/.local/bin/mise" ]]; then
    info "Update mise"
    mise self-update --yes
  fi

  local config
  for config in "${XDG_CONFIG_HOME:-$HOME/.config}/mise/config.toml" "${XDG_CONFIG_HOME:-$HOME/.config}"/mise/conf.d/*.toml; do
    if [[ -L "$config" && ! -e "$config" ]]; then
      warn "Skip mise upgrade and prune: $config links to a missing file, run mise/apply.sh again"
      return
    fi
  done

  info "Update mise tools"
  mise upgrade
  if check_os "$OS_MAC"; then
    info "Update mise packages"
    mise bootstrap packages upgrade
  fi
  info "Cleanup mise"
  mise prune
}

update_gcloud_cli() {
  if ! check_cmd gcloud; then
    info "No gcloud for update"
    return
  fi

  info "Update gcloud components"
  gcloud components update
}

update_rust() {
  if ! check_cmd rustup; then
    info "No rust for update"
    return
  fi

  info "Update rust"
  rustup update
}

update_pip() {
  if ! check_cmd pip3; then
    info "No pip3 for update"
    return
  fi

  info "Update pip3"
  pip3 install --upgrade pip
}

update_zinit() {
  if ! check_exist "${ZINIT_HOME}"; then
    info "No zinit for update"
    return
  fi

  info "Update zinit"
  local outside_any_git_checkout=/
  (cd "$outside_any_git_checkout" && zsh -ic 'zi self-update; zi update -p 20')
}

update_fzf() {
  # install.sh clones fzf here on Linux; Homebrew updates it on macOS
  if ! check_exist "${FZF_HOME}/.git"; then
    info "No fzf repo for update"
    return
  fi

  info "Update fzf"
  git -C "${FZF_HOME}" pull && "${FZF_HOME}/install" --bin
}

update_tmux_plugins() {
  if ! check_exist "${TPM_HOME}"; then
    info "No tpm for update"
    return
  fi

  info "Update tmux plugins"
  "${TPM_HOME}/bin/update_plugins" all
}

main "$@"
