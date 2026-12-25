#
# Powerlevel10k instant prompt
#

# Shows the prompt from a cache while the rest of this file loads, so it stays
# at the top. Code that asks for input in the terminal (a password, a y/n
# question) must go above this block
if [[ -r "${XDG_CACHE_HOME:-$HOME/.cache}/p10k-instant-prompt-${(%):-%n}.zsh" ]]; then
  source "${XDG_CACHE_HOME:-$HOME/.cache}/p10k-instant-prompt-${(%):-%n}.zsh"
fi

#
# Zinit (plugin manager)
#

# Zinit
ZINIT_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}/zinit/zinit.git"
if [[ ! -d $ZINIT_HOME ]]; then
  print -P "%F{33}▓▒░ %F{220}Installing %F{33}DHARMA%F{220} Initiative Plugin Manager (%F{33}zdharma-continuum/zinit%F{220})…%f"
  mkdir -p "$(dirname $ZINIT_HOME)"
fi
if [[ ! -d $ZINIT_HOME/.git ]]; then
  git clone https://github.com/zdharma-continuum/zinit.git "$ZINIT_HOME" && \
    print -P "%F{33}▓▒░ %F{34}Installation successful.%f%b" || \
    print -P "%F{160}▓▒░ The clone has failed.%f%b"
fi
source "${ZINIT_HOME}/zinit.zsh"

# Options for the compinit that zinit's own commands run, such as creinstall
# and cuninstall: -i skips insecure directories instead of asking about them
ZINIT[COMPINIT_OPTS]=-i

autoload -Uz _zinit
(( ${+_comps} )) && _comps[zinit]=_zinit

# Oh My Zsh libraries (key bindings, completion styles, directory and history
# options), loaded first so the settings below override them
ZSH_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/zsh"
[[ -d $ZSH_CACHE_DIR ]] || mkdir -p "$ZSH_CACHE_DIR"
zinit for \
  OMZL::completion.zsh \
  OMZL::directories.zsh \
  OMZL::functions.zsh \
  OMZL::history.zsh \
  OMZL::key-bindings.zsh \
  OMZL::misc.zsh

#
# Exports
#

# History file configuration
typeset -g HISTSIZE=5000 SAVEHIST=5000 HISTFILE=~/.zsh_history

# Keep PATH and fpath entries unique, e.g. in nested shells or when
# ~/.zprofile already added a directory
typeset -U path PATH fpath FPATH

export GOPATH=$HOME/go
export PATH=$PATH:$GOPATH/bin:/usr/local/bin
# Native installers such as claude put binaries here
export PATH=$HOME/.local/bin:$PATH
# fzf cloned by install.sh on Linux, ahead of an older system fzf
[ -d ~/.fzf/bin ] && export PATH=$HOME/.fzf/bin:$PATH
[ -f ~/.cargo/env ] && source ~/.cargo/env
# zsh completions of the Homebrew casks that mise installs, such as Ghostty's.
# Without Homebrew, no brew shellenv adds this directory
if [[ -d /opt/homebrew/share/zsh/site-functions ]]; then
  fpath=(/opt/homebrew/share/zsh/site-functions $fpath)
fi
export LANG="en_US.UTF-8"
# For git, gh, kubectl, and others. NixOS sets nano
if command -v vim >/dev/null 2>&1; then
  export EDITOR=vim
fi
# A zsh that starts with EDITOR=vim uses vi keys. OMZL::key-bindings.zsh turns
# them off, but zinit can fail to load it
bindkey -e

# mise: runtimes and CLI tools. Activation puts them on PATH right away, so
# the command checks below find them
if command -v mise >/dev/null 2>&1; then
  eval "$(mise activate zsh)"
  for _mise_link in ${XDG_CONFIG_HOME:-$HOME/.config}/mise/{config.toml,conf.d/*.toml}(N-@); do
    print -ru2 -- "mise: $_mise_link links to a missing file, run mise/apply.sh again"
  done
  unset _mise_link
  # gh writes its own path into the git credential helper; the shim keeps that
  # path valid after mise upgrades gh and prunes the old version
  _mise_gh=${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims/gh
  if [[ -x $_mise_gh ]]; then
    export GH_PATH=$_mise_gh
  fi
  unset _mise_gh
fi

# fzf key bindings and completion; skipped when fzf is older than 0.48 and
# has no --zsh, which would print "unknown option" in every new shell
if command -v fzf >/dev/null 2>&1 && _fzf_init="$(fzf --zsh 2>/dev/null)"; then
  eval "$_fzf_init"
fi
unset _fzf_init

#
# Aliases
#

if command -v bat >/dev/null 2>&1; then
  alias cat='bat --paging=never'
fi

if command -v eza >/dev/null 2>&1; then
  alias l='eza'     l.='eza -d .*'  la='eza -a' ll='eza -laah'
  # --classify=auto, not -F: eza's zsh completion takes the word after -F as
  # its value, so file names stop completing
  alias ls='eza --classify=auto'
else
  alias l='ls -CF'  l.='ls -d .*'   la='ls -A'  ll='ls -alF'
fi

if command -v htop >/dev/null 2>&1; then
  alias top=htop
fi

alias df='df -h'    du='du -h'      cp='cp -v'  mv='mv -v'

if command -v claude >/dev/null 2>&1; then
  alias cl='cd ~/claude-workspace && CLAUDE_CODE_SUBAGENT_MODEL=opus claude --effort max'
  alias clop='cd ~/claude-workspace && ANTHROPIC_MODEL=claude-opus-5-6[1m] claude --effort max'
  alias clso='cd ~/claude-workspace && ANTHROPIC_MODEL=claude-sonnet-5-6   claude --effort max'

  # A work machine makes cl-work the default with this ~/.zshenv. It sets the
  # default once per process tree, so child shells keep the parent's profile:
  #   if [[ -z $CL_PROFILE_DEFAULTED ]]; then
  #     export CL_PROFILE_DEFAULTED=1
  #     export CLAUDE_CONFIG_DIR=$HOME/.claude-work
  #   fi
  alias cl-pers='unset CLAUDE_CONFIG_DIR'
  alias cl-work='export CLAUDE_CONFIG_DIR=$HOME/.claude-work'
fi

# Git
alias glog_branches="git log --color=always --oneline --decorate --graph --branches"

# Fetch and prune, delete local branches of merged PRs with gh poi after a
# confirmation (it also removes their clean linked worktrees, ignored files
# included), then fast-forward every local branch that is behind its upstream:
# the branch you end up on, the rest, and those checked out in other worktrees
# without uncommitted changes. Diverged branches only get a warning.
# Replaces `hub sync`; needs seachicken/gh-poi.
gsync() {
  git fetch --all --prune || return
  local plan deleted
  if plan=$(gh poi --dry-run) && [[ $plan == *'Deleted branches'* ]]; then
    deleted=${${plan#*Deleted branches}%%Branches not deleted*}
    if [[ $deleted != *'There are no branches'* ]]; then
      print -r -- "gh poi would delete:${deleted%$'\n\n'}"
      if read -q '?Delete them? [y/N] '; then
        print
        gh poi
      else
        print
      fi
    fi
  fi
  local head common branch old upstream track wt dirty rc=0
  head=$(git symbolic-ref -q HEAD)
  common=$(git rev-parse --path-format=absolute --git-common-dir)
  while IFS=: read -r branch old upstream track wt; do
    [[ refs/heads/$branch == "$head" ]] && continue
    case $track in
      '<>') print -ru2 -- "warning: skipped '$branch': diverged from its upstream" ;;
      '<')
        if [[ -z $wt ]]; then
          git fetch -q . "${upstream}:refs/heads/$branch" || { rc=1; continue; }
        elif [[ $(git -C "$wt" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) != "$common" ]] ||
             [[ $(git -C "$wt" symbolic-ref -q HEAD 2>/dev/null) != "refs/heads/$branch" ]]; then
          print -ru2 -- "warning: skipped '$branch': not checked out in $wt"
          continue
        elif ! dirty=$(git -C "$wt" status --porcelain --untracked-files=no); then
          print -ru2 -- "warning: skipped '$branch': cannot check $wt for uncommitted changes"
          continue
        elif [[ -z $dirty ]]; then
          git -C "$wt" merge --ff-only --no-overwrite-ignore -q "$upstream" || { rc=1; continue; }
        else
          print -ru2 -- "warning: skipped '$branch': uncommitted changes in $wt"
          continue
        fi
        print -r -- "Updated branch $branch (was $old)."
        ;;
    esac
  done < <(git for-each-ref --format='%(refname:lstrip=2):%(objectname:short):%(upstream):%(upstream:trackshort):%(worktreepath)' refs/heads)
  git merge --ff-only '@{u}' || rc=1
  return $rc
}

#
# Ghostty
#

# The sprite backgrounds: point pokemon.glsl at another generation,
# pokeball.glsl, miffy.glsl, and miffy3d.glsl at another group, and zoo.glsl
# and zoo3d.glsl at another area, so that the next window, tab, or split shows
# other sprites than this one.
# Every link changes, whichever of them sprites.glsl points at.
# ghostty/apply.sh generates the shaders. Only a shell that Ghostty starts does
# this: in a tmux or herdr pane, TERM_PROGRAM has another value. zf_ln and
# zf_mv are builtins, so no process starts, and nothing prints under the
# instant prompt. The new link gets another name first and then replaces the
# old one in one rename, so a window that starts at the same time does not find
# the link missing
_zshrc_ghostty_shaders() {
  local link
  local -a shaders
  for link in $HOME/.config/ghostty/shaders/{pokemon,pokeball,miffy,miffy3d,zoo,zoo3d}.glsl; do
    shaders=( ${link:r}-*.glsl(N:A) )
    shaders=( ${shaders:#${link:A}} )
    (( $#shaders )) || continue
    zmodload -F zsh/files b:zf_ln b:zf_mv 2>/dev/null || return 0
    zf_ln -sf -- $shaders[RANDOM%$#shaders+1] $link.$$ 2>/dev/null &&
      zf_mv -f -- $link.$$ $link 2>/dev/null
  done
  return 0
}
[[ $TERM_PROGRAM != ghostty ]] || _zshrc_ghostty_shaders
unfunction _zshrc_ghostty_shaders

# sprites picks the sprite background of this machine. config.ghostty loads
# sprites.glsl, a link to pokemon.glsl, pokeball.glsl, miffy.glsl,
# miffy3d.glsl, zoo.glsl, or zoo3d.glsl next to it, and ghostty/apply.sh points
# it at pokemon.glsl the first time. `sprites miffy` points it at miffy.glsl,
# `sprites miffy3d` at the same characters in 3D, and `sprites none` at
# none.glsl, which does not exist: Ghostty skips it and draws no sprites.
# `sprites` alone prints the theme. New windows, tabs, and splits show the
# change at once. As above, the new link gets another name first and replaces
# the old one in one rename
_sprites_themes() {
  # The themes, in reply: the links here that reach a shader, with letters,
  # digits, and underscores in the name. sprites and none are not themes
  reply=( $HOME/.config/ghostty/shaders/*.glsl(N@-.:t:r) )
  reply=( ${reply:#*[^A-Za-z0-9_]*} )
  reply=( ${reply:#(sprites|none)} )
}
sprites() {
  local dir=$HOME/.config/ghostty/shaders
  local link=$dir/sprites.glsl theme key
  local -a reply target
  if (( $# > 1 )); then
    print -ru2 -- "usage: sprites [theme|none]"
    return 2
  fi
  if [[ ! -d $dir ]]; then
    print -ru2 -- "sprites: $dir does not exist: run ghostty/apply.sh"
    return 1
  fi
  # zf_mv would move the new link into a directory instead of replacing it
  if [[ -d $link ]]; then
    print -ru2 -- "sprites: $link is a directory: move it away, then run sprites again"
    return 1
  fi
  if [[ -e $link && ! -L $link ]]; then
    print -ru2 -- "sprites: $link is a file, not a link: move it away, then run sprites again"
    return 1
  fi
  _sprites_themes
  if (( ! $# )); then
    if [[ ! -L $link ]]; then
      print -ru2 -- "sprites: no theme is set: run ghostty/apply.sh"
      return 1
    fi
    zmodload -F zsh/stat b:zstat && zstat -A target -L +link -- $link || return 1
    theme=${target[1]:t:r}
    print -r -- $theme
    if [[ $theme != none ]] && (( ! ${reply[(Ie)$theme]} )); then
      print -ru2 -- "sprites: no $theme shaders in $dir: run ghostty/apply.sh"
      return 1
    fi
    return 0
  fi
  theme=$1
  if [[ $theme != none ]]; then
    if [[ -z $theme || $theme == *[^A-Za-z0-9_]* || $theme == sprites ]]; then
      print -ru2 -- "sprites: $theme is not a theme"
      return 1
    fi
    if (( ! ${reply[(Ie)$theme]} )); then
      print -ru2 -- "sprites: no $theme shaders in $dir: run ghostty/apply.sh"
      return 1
    fi
  fi
  zmodload -F zsh/files b:zf_ln b:zf_mv &&
    zf_ln -sf -- $theme.glsl $link.$$ &&
    zf_mv -f -- $link.$$ $link || return 1
  [[ $OSTYPE == darwin* ]] && key='⌘⇧,' || key='ctrl+shift+,'
  [[ $theme != none ]] || theme='no sprites'
  print -r -- "New windows show $theme: press $key to reload the config and switch the open ones"
}
_sprites() {
  local -a reply
  _sprites_themes
  (( CURRENT == 2 )) && compadd -- $reply none
}
# compdef does not exist before compinit, which runs after the first prompt
# (Load plugins, below): zinit saves the call and makes it after compinit
(( ! $+functions[zicompdef] )) || zicompdef _sprites sprites

#
# Load plugins
#

# compinit -C loads the dump as it is and skips the scan of every fpath
# directory. The signature brings back what that scan is for: after a
# completion directory changed (a file added or removed, a new NixOS
# generation, another zsh version), the next shell runs the full compinit,
# which rebuilds the dump when it is stale. The dump is not ~/.zcompdump:
# Ubuntu's /etc/zsh/zshrc runs compinit on that file before zinit adds its
# completions to fpath, and zinit's commands rebuild it, so -C would load a
# dump that the signature does not describe
_zshrc_compinit() {
  local dump=${ZDOTDIR:-$HOME}/.zcompdump-zshrc
  local -a dirs=( $^fpath(N-/:A) ) changed
  zmodload -F zsh/stat b:zstat && zstat -A changed -F '%s.%N' +ctime -- $dirs
  local signature="$ZSH_VERSION $dirs $changed"
  autoload -Uz compinit
  if [[ -s $dump && -r $dump.sig && $signature == "$(<$dump.sig)" ]]; then
    compinit -C -d $dump
  else
    compinit -i -d $dump
    print -r -- $signature >| $dump.sig
    zcompile -- $dump.$$.zwc $dump && command mv -f -- $dump.$$.zwc $dump.zwc
  fi
  unfunction _zshrc_compinit
}

# Fast-syntax-highlighting, autosuggestions and completions load after the
# first prompt. compinit runs here: on NixOS /etc/zshrc does not run it.
# light-mode: zinit's tracking of what a plugin defines took longer than
# compinit and the three plugins together
zinit wait lucid light-mode for \
  atinit"_zshrc_compinit; zicdreplay" \
    zdharma-continuum/fast-syntax-highlighting \
  atload"_zsh_autosuggest_start" \
    zsh-users/zsh-autosuggestions \
  blockf \
    zsh-users/zsh-completions

# Powerlevel10k
zinit ice depth=1
zinit light romkatv/powerlevel10k

# To customize prompt, run `p10k configure` or edit ~/.p10k.zsh.
[[ ! -f ~/.p10k.zsh ]] || source ~/.p10k.zsh

# mise prints during startup when a tool is missing or a config is not trusted.
# With the verbose instant prompt, p10k adds its long warning about console
# output to each such message; quiet shows the message alone. Off stays off
if [[ $POWERLEVEL9K_INSTANT_PROMPT == verbose ]]; then
  typeset -g POWERLEVEL9K_INSTANT_PROMPT=quiet
fi

# herdr
[[ $TERM_PROGRAM != herdr ]] || export CLAUDE_CODE_FORCE_TERMINAL_IMAGES=1
