# dotfiles
- Shell: Zsh + Zinit + Powerlevel10k
- Terminal: Ghostty + tmux (TPM + Catppuccin + SessionX) + herdr
- Editor: Vim, VSCode

---

## Install
```console
./install.sh
```

On NixOS, `./install.sh` runs `nix/apply.sh` where other Linux machines run `apt update`: it prints the diff from `/etc/nixos/configuration.nix` to `nix/configuration.nix`, keeps the old file as `/etc/nixos/configuration.nix.bak` when the two differ (an older `.bak` is replaced), copies the file and `nix/fcitx5-projectkey.nix`, the package that it imports, to `/etc/nixos/`, and runs `sudo nixos-rebuild switch`. `nix/configuration.nix` is written for one machine: when a `/dev/disk/` device that it names, such as the encrypted swap, does not exist, for example on another machine or after a reinstall, `nix/apply.sh` changes nothing and exits 1. Adapt the file to the machine, then run it again. That configuration provides mise, so `./install.sh` does not install mise there, even when `nix/apply.sh` fails.

### Install (excluding devtools)
```console
NO_DEV=1 ./install.sh
```

<details>
<summary>Post Install Setup</summary>

- zsh use `p10k` theme
  - Open Ghostty and type `p10k configure` to configure prompt style
  - `zsh/.zshrc` already has the instant prompt block of p10k and loads `~/.p10k.zsh`, so `p10k configure` does not ask to change `~/.zshrc`
  - `zsh/.zshrc` turns the `Verbose` instant prompt mode into `Quiet`: with `Verbose`, p10k adds a long warning each time mise prints during startup, for example about a missing tool. `Off` stays off
  - Ghostty uses the Nerd Fonts v3 `MesloLGS Nerd Font Mono` that `install.sh` installs (`nix/configuration.nix` on NixOS), so `~/.p10k.zsh` needs `POWERLEVEL9K_MODE=nerdfont-v3`: `p10k configure` in Ghostty sets it
- tmux installs its plugins on first start
  - Needs `git`, network access and a [Nerd Font](https://www.nerdfonts.com)
  - `prefix + I` installs plugins, `prefix + U` updates them
  - `prefix + C-f` opens the SessionX session switcher (needs `fzf`)
- [Project Key](https://github.com/KoukeNeko/Project-Key) is the input method on NixOS and macOS
  - NixOS: run `gsettings set org.gnome.shell enabled-extensions "['kimpanel@kde.org', 'project-key@koukeneko.github.io']"`, log out and in, then run `projectkey-settings --welcome` to add it to Fcitx5. The GNOME extension shows its candidate window
  - macOS: add it in System Settings > Keyboard > Input Sources
- `gsync` needs the [gh-poi](https://github.com/seachicken/gh-poi) extension of `gh`
  - `./install.sh` installs it when `gh` is logged in
  - Otherwise run `gh auth login`, then `gh extension install seachicken/gh-poi`

</details>

<details>
<summary>Optional Post Install Steps</summary>

1. Ghostty
  - Use a different theme
    - `ghostty +list-themes` previews the themes that Ghostty includes
    - Set `theme` in `ghostty/config.ghostty`

2. VSCode
  - [VSCode - Launching from the command line](https://code.visualstudio.com/docs/setup/mac#_launching-from-the-command-line) to add `code` command to terminals

</details>

## Tools and packages (mise)
[mise](https://mise.jdx.dev) installs what `mise/global.toml` and `mise/dev.toml` list:
- `[tools]`: the runtimes (Node.js, pnpm, Go, Java, Deno, Python) and the command-line tools, such as tmux, ffmpeg, and kubectl, on macOS and Linux alike. Entries with `os = ["macos"]`, such as colima, replace Homebrew formulae and casks that only the Mac had.
- `[bootstrap.packages]`: the host packages: apt packages on Debian and Ubuntu, and on macOS the apps and the Nerd Font as Homebrew casks. mise installs the casks into `/Applications`, `~/Library/Fonts`, and `~/Library/Input Methods` itself, so the Homebrew program is not needed. It links their zsh completions, such as Ghostty's, into `/opt/homebrew/share/zsh/site-functions`, which `zsh/.zshrc` adds to `fpath`. The input method, Project Key, needs mise 2026.12.4 or later: run `mise self-update` first on a Mac with an older mise.

Rust stays with rustup. On NixOS, `nix/configuration.nix` installs mise but not the tools that mise installs on Linux, so `gh`, `jq`, tmux, Python, Node.js, and the other `[tools]` entries come only from mise there.

`./install.sh` installs mise, except on NixOS, where `nix/configuration.nix` provides it, and runs `mise/apply.sh`. On a machine that is already set up, run:
```console
mise/apply.sh
```

It links `mise/global.toml` to `~/.config/mise/config.toml` and, unless `NO_DEV` is set, `mise/dev.toml` to `~/.config/mise/conf.d/dev.toml`. For login shells it adds the mise shims to `~/.zprofile`, and `/opt/homebrew/bin` on a Mac without Homebrew. Then it runs `mise bootstrap --only packages`, which asks before it installs packages, and `mise install`. When a package fails to install, it still installs the tools and exits 1 at the end. `zsh/.zshrc` activates mise in interactive shells, and `link.sh` links it to `~/.zshrc`. On a machine where `~/.zshrc` is still an older copy, run `./link.sh`: without the activation, a terminal finds no mise tool.

On a Mac, `mise/dev.toml` runs Docker with colima instead of Docker Desktop: run `colima start` before the first `docker` command. `docker compose` and `docker buildx` work through the links that `mise install` writes to `~/.docker/cli-plugins`, and `docker login` keeps credentials in the Keychain through `docker-credential-osxkeychain`. On a Mac that ran Docker Desktop, change `"credsStore": "desktop"` to `"credsStore": "osxkeychain"` in `~/.docker/config.json`, or `docker` fails to find `docker-credential-desktop`.

On Linux, the Docker engine and the `docker` command come from the system, and mise installs only `docker-compose`. `mise install` writes the same link to `~/.docker/cli-plugins` there, so `docker compose` runs the mise Compose and not the plugin that the system docker includes.

`zsh/.zshrc` also points `GH_PATH` at the mise shim of `gh`, so `gh auth login` and `gh auth setup-git` write a Git credential helper that still works after `mise upgrade`. On a machine where either ran before this setup, run `gh auth setup-git` again.

The links point into the checkout that runs `mise/apply.sh`, so run it from the main checkout and keep `mise/` there: it refuses to run from a worktree. When a link breaks, for example on a branch without `mise/`, new shells print a warning and `./update.sh` skips `mise upgrade` and `mise prune`; run `mise/apply.sh` again.

To add a tool, run `mise use -g <tool>`. It installs the tool and writes it through the link into `mise/global.toml`, so commit the change. For a tool that `NO_DEV` machines skip, add it to `mise/dev.toml`. To add a package, add a `"<manager>:<package>"` entry under `[bootstrap.packages]`, with `os = "macos"` on Homebrew entries. Then run `mise/apply.sh`.

## Update
```console
./update.sh
```

On NixOS this also upgrades the system through `nix/apply.sh --upgrade`. To apply `nix/configuration.nix` without upgrading:
```console
nix/apply.sh
```

`./update.sh` does not update Project Key on NixOS, and the update button in its settings runs a script that does not support NixOS. To update it, change `version` and the hashes in `nix/fcitx5-projectkey.nix`: the release tag of [Project Key](https://github.com/KoukeNeko/Project-Key) names the McBopomofo commit in `MCBOPOMOFO_COMMIT`, the llama.cpp release in `LLAMA_RELEASE`, the model releases in `tools/bigram-trainer/fetch-models.sh`, and their hashes in `models.sha256` and `japanese.sha256` beside it. Nix prints the new hash when a source changes, and the build stops when a pinned commit, release, or model does not match the release tag.

tmux plugins update through TPM. Catppuccin is pinned to a tag in `tmux/.tmux.conf`: to upgrade it, change the tag, remove `~/.tmux/plugins/tmux` and press `prefix + I`.

## Zsh, tmux, Vim, and VS Code
`./install.sh` runs `link.sh`. On a machine that is already set up, run:
```console
./link.sh
```

It links `zsh/.zshrc` to `~/.zshrc`, `tmux/.tmux.conf` to `~/.tmux.conf`, and `vim/.vimrc` to `~/.vimrc`. On macOS it also links `.vscode/settings.json` to the user settings of VS Code, `~/Library/Application Support/Code/User/settings.json`. The programs read the files through the links, so a change in the checkout, for example from `git pull`, needs no copy step: open a new shell, press `prefix + r` in tmux, or start Vim again. Writes go through the links too: a program that appends to `~/.zshrc` changes `zsh/.zshrc`, and a setting that you change in VS Code changes `.vscode/settings.json`. `git status` shows these changes.

For VSCodium, which `nix/configuration.nix` installs, `.vscode/apply_vscodium.sh` links `.vscode/settings.json` to `~/.config/VSCodium/User/settings.json` in the same way. On NixOS, `./install.sh` runs it after `link.sh`.

A file that is already at one of the paths and is a copy of the repo file becomes the link. A file that differs moves to `<path>.bak` first. When that `.bak` already exists, the script changes neither file, links the other files, and exits 1: move one of them away and run it again. A path that already is the repo file, through `ZDOTDIR` or a linked directory, stays as it is.

The links point into the checkout that runs the script, so run it from the main checkout: each script refuses to run from a worktree. The config follows the branch of that checkout. After you move the checkout to another directory, run `./link.sh`, `mise/apply.sh`, and `ghostty/apply.sh` again from the new directory, and on NixOS also `.vscode/apply_vscodium.sh`: until then the links are broken, and a new shell starts without the zsh config.

## Vim
`vim/.vimrc` is one file without a plugin manager. The Catppuccin Mocha theme and the `gcc` commands come with Vim. An older Vim starts without them: Catppuccin needs 9.1.2111 or later. Before that, Vim uses `habamax`, or its default colors when it has no `habamax`, like the Vim 8.2 of Ubuntu 22.04. The background is transparent, so the sprites of Ghostty show behind the text, and the terminal needs a dark theme.

| Key | What it does |
|---|---|
| `Space w`, `Space q` | Save, close |
| `Space /` | Hide the search highlight until the next search |
| `Space y`, `Space p` | Copy to the clipboard, paste from it. `Space y y` copies a line |
| `Space h`, `j`, `k`, `l` | Move to the window on the left, below, above, or on the right |
| `Ctrl-h`, `Ctrl-l` | Previous tab, next tab. `Ctrl-←` and `Ctrl-→` do the same, but by default macOS takes them to switch desktops |
| `Ctrl-t c`, `Ctrl-t o`, `Ctrl-t k` | New tab, open a file in a new tab, close the tab |
| `gcc`, `gc` | Comment a line, or a selection or motion. The same key removes the comment |
| `F2`, `F4`, `F7`, `\p` | Turn the spell check, line numbers, invisible characters, or paste mode on and off |
| `F3` | Highlight the cursor line, the column, both, or neither |
| `F5` | Run the text, or the selected lines, without saving: `.py`, `.sh`, `.pl`, and `.rb`. The interpreter gets them through a pipe, so the program cannot read the keyboard |
| `F8`, `F9` | Change tabs to spaces, CRLF to LF |

Undo works after a file was closed: Vim keeps the history in `~/.local/state/vim/undo`, except for files in temporary directories. `sudoedit` and `kubectl edit` put secrets in temporary files, so a Vim that opened one also saves nothing to `~/.viminfo`. On NixOS, Vim has no clipboard support, so `Space y` and `Space p` run `wl-copy` and `wl-paste`. Without a clipboard they use a Vim register: on NixOS over SSH, and with the `vim` package of Debian 13, Ubuntu 24.04, or older. `zsh/.zshrc` sets `EDITOR` to `vim`, so `git commit` and `gh` open Vim too.

## Ghostty
`./install.sh` runs `ghostty/apply.sh`. On a machine that is already set up, run:
```console
ghostty/apply.sh
```

It links `ghostty/config.ghostty` to `~/.config/ghostty/config.ghostty`, and the font size file of the OS, `ghostty/macos.ghostty` or `ghostty/linux.ghostty`, next to it. `config.ghostty` loads both with `config-file = ?...`, and Ghostty skips the one that is not linked. The sizes differ because Ghostty converts points at 72 dpi on macOS and at 96 dpi on Linux: 16 on macOS is the size of 12 on Linux. The script also moves an existing `~/.config/ghostty/config` to `config.bak`, because Ghostty loads that file next to `config.ghostty`.

`TERM` stays `xterm-ghostty`: the `sudo` shell integration feature keeps its terminfo under `sudo`, and `ssh-env` sends `xterm-256color` to SSH hosts. Ghostty already sends `ESC b` and `ESC f` for `⌥←` and `⌥→`, so it needs no key mapping. Ghostty reads the files through the links: after a change, press `⌘⇧,` (`ctrl+shift+,` on Linux) to reload them. `ghostty +show-config --default --docs` shows all the options.

The links point into the checkout that runs `ghostty/apply.sh`, so run it from the main checkout: it refuses to run from a worktree. On a branch without `ghostty/`, Ghostty starts with its defaults.

### Pokémon background
`ghostty/apply.sh` also runs `ghostty/pokemon_shader.py`, which makes Ghostty draw Pokémon behind the text. Each one walks to a random point and rests there, and the ones in a `fly` list also hover up and down. Text and cells with their own background color stay in front. The animation also runs in the windows and splits without the focus: remove `custom-shader-animation` from `ghostty/config.ghostty` to run it only in the focused one, which needs less GPU time. A Pokémon color that would make the default text hard to read behind it gets darker, so that the text keeps a contrast of 3 to 1. A machine can show [three Pokémon with Poké Balls](#poké-ball-background), [Miffy and her friends](#miffy-background), or [zoo animals](#zoo-background) instead.

The script reads `ghostty/pokemon.toml`, downloads the sprites of its Pokémon from a pinned commit of [jakobhoeg/vscode-pokemon](https://github.com/jakobhoeg/vscode-pokemon) to `~/.cache/dotfiles/pokemon-sprites`, and writes one shader for each generation table to `~/.config/ghostty/shaders/pokemon-<table>.glsl`. `pokemon.glsl` in that directory is a link to one of them. The sprites belong to Nintendo, Creatures, and GAME FREAK: they and the shaders that contain them stay out of this repo. The script needs Python 3.11 or later, and the network for a Pokémon that is not in the cache. When it fails, `ghostty/apply.sh` prints a warning and Ghostty stays as it was. The shaders need Ghostty 1.3 or later: an older Ghostty does not compile them and shows no Pokémon.

Each shell that Ghostty starts points the link at another generation (`_zshrc_ghostty_shaders` in `zsh/.zshrc`), so the next window, tab, or split shows other Pokémon. The same function points the Poké Ball link and the two Miffy links at another group, and the two zoo links at another area. A shell in tmux or herdr does not change the links. On Linux, a pane also reloads the shader when a split opens or closes next to it.

To change the Pokémon, their size, opacity, speed, or the contrast of the text, edit `ghostty/pokemon.toml`, run `ghostty/apply.sh`, and reload the Ghostty config or open a new window. Run `ghostty/apply.sh` also after a change of `alpha-blending` in the Ghostty config, because the script writes the shaders for the color space that is set when it runs. To turn the background off on one machine, run `sprites none` (see [Switching the background](#switching-the-background)). To turn it off on every machine, remove the `custom-shader` line from `ghostty/config.ghostty` and reload the config. In a window that stays open for several days the Pokémon move in visible steps, because Ghostty gives the shader the time as a 32-bit float: a new window moves smoothly again.

### Poké Ball background
`ghostty/apply.sh` also runs `ghostty/pokeball_shader.py`, which writes shaders that draw three Pokémon and three Poké Balls. The first two Pokémon of a group kick one ball each and run after it, and the third one walks or flies as in the Pokémon background. One more ball wobbles three times and then turns into another kind of the `balls` list. After `swap` seconds the wobbling ball moves to another place and the kicked balls become other kinds. The text stays readable in the same way. `sprites pokeball` shows this background on this machine: see [Switching the background](#switching-the-background).

The script reads `ghostty/pokeball.toml`. Each table is one group of Pokémon: the script writes `~/.config/ghostty/shaders/pokeball-<table>.glsl` for each, and `pokeball.glsl` is a link to one of them. The other settings are those of `ghostty/pokemon.toml`, with `balls` for the kinds of balls, `wobble` and `chase` for the seconds between two wobbles and between two kicks, and `swap`. The Pokémon come from the source of the Pokémon background, to `~/.cache/dotfiles/pokeball-sprites`, and the icons of the balls from a pinned commit of [PokeAPI/sprites](https://github.com/PokeAPI/sprites), to `~/.cache/dotfiles/pokeball-items`. The icons belong to Nintendo, Creatures, and GAME FREAK, as the sprites do: they and the shaders that contain them stay out of this repo. An icon with more than 15 colors, as the balls of Hisui have, is reduced to 15 colors. The script needs the network for a Pokémon or a ball that is not in the cache.

To change the groups or the balls, edit `ghostty/pokeball.toml`, run `ghostty/apply.sh`, and reload the Ghostty config or open a new window. `balls = []` leaves the three Pokémon without balls.

### Miffy background
`ghostty/apply.sh` also runs `ghostty/miffy_shader.py`, which writes shaders that draw Miffy and her friends instead of Pokémon. They walk, rest, and fly in the same way, and the text stays readable in the same way. `sprites miffy` shows them on this machine: see [Switching the background](#switching-the-background).

The script reads `ghostty/miffy.toml`. `repository` and `commit` name a GitHub repository and a full commit SHA of it, and each table is one group of sprites that show up together: the script writes `~/.config/ghostty/shaders/miffy-<table>.glsl` for each, and `miffy.glsl` is a link to one of them. The other settings are those of `ghostty/pokemon.toml`. `gh` downloads the sprites of that commit to `~/.cache/dotfiles/miffy-sprites`, so the script needs `gh` with a login that can read the repository, except when every sprite is already in the cache. On a new machine, `./install.sh` runs `ghostty/apply.sh` before you log in to `gh`: run `ghostty/apply.sh` again after `gh auth login`.

The repository in `ghostty/miffy.toml` is private. With another login, or without one, `ghostty/apply.sh` prints one line that says why it skipped the Miffy shaders, and the Pokémon background works as before. Miffy belongs to Mercis bv: this repo holds no picture of her and distributes none, and the shaders that contain the sprites stay out of it.

To use your own sprites, put them in a GitHub repository as `sprites/<name>/walk.gif` and `sprites/<name>/idle.gif`, set `repository` and `commit` in `ghostty/miffy.toml`, list the names in its tables, and run `ghostty/apply.sh`. A name has letters, digits, and underscores only. Each GIF is square, with a side that is a multiple of 8 and at most 96 pixels, without interlace, and with at most 64 frames. The two files of a sprite have the same size and at most 15 colors together. The frames of `walk.gif` and `idle.gif` face right: the shader mirrors them while a sprite walks left and while it rests after that walk. After a new commit of the sprites, put its SHA into `commit` and run `ghostty/apply.sh` again.

#### Miffy in 3D
`ghostty/apply.sh` also runs `ghostty/miffy3d_shader.py`, which writes the same groups again as `~/.config/ghostty/shaders/miffy3d-<table>.glsl`, with the link `miffy3d.glsl`. `sprites miffy3d` shows them, and `sprites miffy` goes back to the flat ones. In 3D, a character with depth turns toward where it walks: it turns there in 0.4 seconds when the walk starts, and back toward you after it arrives.

The script reads the same `ghostty/miffy.toml`, and it takes the sprites from `sprites3d/<name>/` of that repository and commit, to `~/.cache/dotfiles/miffy3d-sprites`. There, the `walk.gif` of a sprite that turns holds several square cells side by side in each frame, at most 16: one for each direction of the walk, at equal steps from a walk toward the viewer in the first cell to a walk away in the last cell. With an odd number of cells, the middle cell walks to the right. Each cell walks to the right, and the shader mirrors it for the directions to the left. All cells of all frames together are at most 64. `idle.gif` stays one square, as large as a cell. A sprite that does not turn has the two files of `sprites/` there, with one cell.

On a light theme, a character with depth also has a shade on its body and its shadow on the ground. On a dark theme it is flat: a shade does not show well there, and a shadow is lighter than the background. A theme is light when its default text is not brighter than its background. The script takes the pictures with shadows from `sprites3d-shaded/<name>/` of the same repository and commit, which has the files of `sprites3d/<name>/` in the same format. A frame there without its shade and its shadow is the frame of `sprites3d/`, so the shader holds the pixels once, with one set of colors for each kind of theme.

### Zoo background
`ghostty/apply.sh` also runs `ghostty/zoo_shader.py`, which writes shaders that draw zoo animals instead of Pokémon: a lion, a penguin, a panda, the sleigh of Santa, and others. They walk, rest, and fly in the same way, and the text stays readable in the same way. Most of them walk as a side view and turn to face you when they rest. `sprites zoo` shows them on this machine: see [Switching the background](#switching-the-background).

The script reads `ghostty/zoo.toml`. Each table is one area of the zoo: the script writes `~/.config/ghostty/shaders/zoo-<table>.glsl` for each, and `zoo.glsl` is a link to one of them. The other settings are those of `ghostty/pokemon.toml`. The sprites come from a pinned commit of [mayone/zoo-sprites](https://github.com/mayone/zoo-sprites), over HTTPS, to `~/.cache/dotfiles/zoo-sprites`. The script needs no `gh`, and it needs the network only for an animal that is not in the cache.

The animals are original drawings, and their repository gives them to the public domain under CC0 1.0. This repo still holds no picture: the script downloads them.

To change the areas, edit `ghostty/zoo.toml` with names from `sprites/` of the pinned commit, run `ghostty/apply.sh`, and reload the Ghostty config or open a new window.

To show newer sprites, put the full SHA of a newer commit of the sprite repository into `COMMIT` in `ghostty/zoo_shader.py` and run `ghostty/apply.sh` again.

`ghostty/test_zoo_shader.py` pins the areas, the commit, and the names of its sprites: update it with either change.

#### The zoo in 3D
`ghostty/apply.sh` also runs `ghostty/zoo3d_shader.py`, which writes the same areas again as `~/.config/ghostty/shaders/zoo3d-<table>.glsl`, with the link `zoo3d.glsl`. `sprites zoo3d` shows them, and `sprites zoo` goes back to the flat ones. In 3D, an animal turns toward where it walks, and back toward you after it arrives, as [Miffy in 3D](#miffy-in-3d) does. The bunny, the bird, and the butterfly have one view, so they do not turn.

The script reads the same `ghostty/zoo.toml`, and it takes the sprites from `sprites3d/<name>/` and `sprites3d-shaded/<name>/` of the commit that `ghostty/zoo_shader.py` pins, to `~/.cache/dotfiles/zoo3d-sprites`. On a light theme, each animal also has a shade on its body, and an animal that does not fly has its shadow on the ground. A dark theme shows neither.

### Switching the background
`config.ghostty` loads `~/.config/ghostty/shaders/sprites.glsl`, a link to `pokemon.glsl`, `pokeball.glsl`, `miffy.glsl`, `miffy3d.glsl`, `zoo.glsl`, or `zoo3d.glsl` next to it. The first run of `ghostty/apply.sh` points it at `pokemon.glsl`, and later runs of `ghostty/apply.sh` and `./install.sh` keep it. `sprites` in `zsh/.zshrc` changes it on this machine:

```
sprites miffy     # Miffy and her friends
sprites miffy3d   # Miffy and her friends in 3D
sprites zoo       # zoo animals
sprites zoo3d     # zoo animals in 3D
sprites pokemon   # Pokémon
sprites pokeball  # three Pokémon and three Poké Balls
sprites none      # no background
sprites           # print the theme, or none
```

Tab completes the names. `sprites` takes a theme only when `ghostty/apply.sh` wrote its shaders: on a machine that cannot read the Miffy sprites, `sprites miffy` says that there are no Miffy shaders and changes nothing. New windows, tabs, and splits show the change at once. To switch the open ones too, press `⌘⇧,` (`ctrl+shift+,` on Linux), which reloads the config.

A machine that was set up before `sprites.glsl` existed has no such link: run `ghostty/apply.sh` once, or Ghostty shows no background after it reloads the config.

### Tests of the background scripts
`python3 -m unittest discover -s ghostty -p 'test_*.py'` runs the tests: `test_sprite_shader.py` for `ghostty/sprite_shader.py`, the generator that the backgrounds share, `test_pokemon_shader.py`, `test_pokeball_shader.py`, `test_miffy_shader.py`, `test_miffy3d_shader.py`, `test_zoo_shader.py`, and `test_zoo3d_shader.py` for the six scripts that run it, `test_sprites.py` for `sprites` and the link changes of a new shell in `zsh/.zshrc`, and `test_apply.py` for the generators that `ghostty/apply.sh` runs and the link that it makes. With `glslangValidator` on the `PATH`, three of them also compile shaders.

## Claude Code
`./install.sh` installs Claude Code with the native installer when `~/.local/bin/claude` does not exist:
```console
curl -fsSL https://claude.ai/install.sh | bash
```

The installer links `~/.local/bin/claude` to a version in `~/.local/share/claude/versions/`, and `zsh/.zshrc` puts `~/.local/bin` on `PATH`. Claude Code updates itself in the background, so `./update.sh` does not update it: `claude update` updates it at once. `./uninstall.sh` removes the two paths and keeps `~/.claude`.

## Claude Code statusline
`./install.sh` sets it up. On a machine that is already set up, run:
```console
claude/install-statusline.sh
```

It copies `claude/statusline.sh` to `~/.claude/statusline.sh`, installs the pinned `ccusage` into `~/.claude/statusline/` with `npm ci`, and points `statusLine` in `~/.claude/settings.json` (and in `~/.claude-work/settings.json` when that profile exists) at the copy. It needs `jq`. Without `npm`, the statusline uses `ccusage` from `PATH`. The copy does not follow the repo: run the installer again after changing `claude/statusline.sh`, `claude/package.json`, or `claude/package-lock.json`.

To upgrade `ccusage`, run `npm install --prefix claude --save-exact ccusage@<version>` and commit `claude/package.json` and `claude/package-lock.json`.

## herdr
[herdr](https://herdr.dev) runs coding agents in terminal panes that a background server keeps alive, and its sidebar shows which agents are working, blocked, or idle. mise installs it from `mise/global.toml`, and `./install.sh` sets it up. On a machine that is already set up, run:
```console
herdr/apply.sh
```

It copies `herdr/config.toml` to `~/.config/herdr/config.toml` and installs herdr's Claude Code integration in each Claude profile that exists (`~/.claude` and `~/.claude-work`). It names a profile that it skips: run it again once that profile exists. The integration is a `SessionStart` hook in `settings.json` that runs `hooks/herdr-agent-state.sh`: it lets herdr resume the same Claude session after the herdr server restarts. The hook needs `python3` and does nothing outside a herdr pane.

The server takes its environment from the shell that starts it, and herdr resumes every session in that environment, so a session comes back only when its `CLAUDE_CONFIG_DIR` matches the server's. A session started with `CLAUDE_CONFIG_DIR=~/.claude-work` in a server started without it is looked up in `~/.claude`, where it does not exist: run `claude --resume` with `CLAUDE_CONFIG_DIR=~/.claude-work` to get it back.

The copy does not follow the repo: run the script again after changing `herdr/config.toml`, and press `prefix+shift+r` in a running herdr to reload its config. The script moves an existing config that differs to `config.toml.bak`, so to keep a change made in herdr's Settings screen, copy it into `herdr/config.toml`.

Start herdr with `herdr`. The prefix is `ctrl+b`, as in tmux: `prefix+?` lists the keys, `prefix+q` detaches and leaves the agents running, and `herdr` attaches again. Inside tmux, press `ctrl+b` twice to reach herdr's prefix.

`./update.sh` upgrades herdr through `mise upgrade`; `herdr update` does not update a mise install. A running server stays on the old version until `herdr server stop`, which also stops its panes. Run `herdr/apply.sh` again when `herdr integration status` shows the Claude integration as outdated.

## Uninstall
```console
./uninstall.sh
```

---

## Exception Handling

#### Cannot choose prompt style in `p10k configure`
- Make sure Terminal
  - Use Powerline glyphs
  - Use `xterm-256color`

#### Powerline Font not installed after `p10k configure`
- Manually install [MesloLGS NF](https://github.com/romkatv/powerlevel10k#manual-font-installation) and set Terminal font

#### tmux status line has no theme, or icons show as boxes
- Plugins install on the first start with network access, press `prefix + I` to retry and `prefix + r` to reload
- Set a Nerd Font as Terminal font; the SessionX key hints need Nerd Fonts 2.3 or newer, and a `MesloLGS NF` downloaded before April 2023 is older than that

---

## References
- [Shell Style Guide](https://google.github.io/styleguide/shellguide.html)
- [Nerd Fonts - Homebrew Fonts](https://github.com/ryanoasis/nerd-fonts#option-4-homebrew-fonts)
- [Zinit](https://github.com/zdharma-continuum/zinit)
- [Powerlevel10k](https://github.com/romkatv/powerlevel10k)
- [How to Install GCC (build-essential) on Ubuntu 20.04](https://linuxize.com/post/how-to-install-gcc-on-ubuntu-20-04/)

#### dotfiles
- [dt665m/dotfiles](https://github.com/dt665m/dotfiles)

#### zsh
- [awesome-zsh-plugins](https://github.com/unixorn/awesome-zsh-plugins)
- [Zinit wiki](https://zdharma-continuum.github.io/zinit/wiki/)
- [zdharma/zinit-configs/zshrc.zsh](https://github.com/zdharma-continuum/zinit-configs/blob/master/psprint/zshrc.zsh)
- [dgo-/dotfiles/zsh/zshrc](https://github.com/dgo-/dotfiles/blob/master/zsh/zshrc)

#### vim
- [lwhsu/rc/.vimrc](https://github.com/lwhsu/rc/blob/master/.vimrc)
- [amix/vimrc](https://github.com/amix/vimrc)
- [pellaeon/Dotfiles/vimrc](https://github.com/pellaeon/Dotfiles/blob/master/vimrc)
- [Characters per line (CPL)](https://en.wikipedia.org/wiki/Characters_per_line)

#### tmux
- [gpakosz/.tmux](https://github.com/gpakosz/.tmux)
- [tmux-plugins/tpm](https://github.com/tmux-plugins/tpm)
- [catppuccin/tmux](https://github.com/catppuccin/tmux)
- [omerxx/tmux-sessionx](https://github.com/omerxx/tmux-sessionx)