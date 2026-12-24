import argparse
import hashlib
import http.client
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

MAX_SIDE = 96
MAX_FRAMES = 64
MAX_COLORS = 15
MAX_DIRECTIONS = 16
DEFAULT_SETTINGS = {"scale": 3.0, "opacity": 0.6, "speed": 24.0, "segment": 24.0, "contrast": 3.0}
BALL_SETTINGS = {"wobble": 11.0, "chase": 9.0, "swap": 300.0}
SHORTEST_WOBBLE = 3.0
SPRITE_NAME = re.compile(r"[A-Za-z0-9_]+")
GENERATION_NAME = re.compile(r"[A-Za-z0-9_-]+")
BALL_NAME = re.compile(r"[a-z0-9-]+")
SOURCE_SETTINGS = {
    "repository": (re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"), "a GitHub repository as owner/name"),
    "commit": (re.compile(r"[0-9a-f]{40}"), "a full commit SHA of 40 lowercase hexadecimal digits"),
}
SKIPPED = 3
GHOSTTY_APP = "/Applications/Ghostty.app/Contents/MacOS/ghostty"
MAX_DOWNLOAD_BYTES = 1 << 20
GH_TIMEOUT = 20
GH_NOT_LOGGED_IN = 4
GH_NOT_FOUND = "(HTTP 404)"
GITHUB_REPOSITORY_URL = "https://api.github.com/repos/{repository}"
GITHUB_FILE_URL = re.compile(r"https://api\.github\.com/repos/([^/]+/[^/]+)/.+")
DOWNLOAD_WORKERS = 8
GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
GIF_EXTENSION = 0x21
GIF_GRAPHIC_CONTROL = 0xF9
GIF_IMAGE = 0x2C
GIF_TRAILER = 0x3B
GIF_COLOR_TABLE_FLAG = 0x80
GIF_INTERLACE_FLAG = 0x40
GIF_TRANSPARENCY_FLAG = 0x01
GIF_DISPOSE_TO_BACKGROUND = 2
GIF_DISPOSE_TO_PREVIOUS = 3
MAX_ICON_SIDE = 32
BALL_CELL = 32
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_INDEXED = 3
PNG_RGBA = 6
PNG_BIT_DEPTHS = {PNG_INDEXED: (1, 2, 4, 8), PNG_RGBA: (8,)}
PNG_FILTER_NONE = 0
PNG_FILTER_SUB = 1
PNG_FILTER_UP = 2
PNG_FILTER_AVERAGE = 3
PNG_FILTER_PAETH = 4
OPAQUE_FROM = 128

Color = tuple[int, int, int]
Pixel = Color | None


class ShaderError(Exception):
    pass


class SourceUnavailable(ShaderError):
    pass


@dataclass(frozen=True)
class Source:
    commit: str
    urls: tuple[str, ...]
    page: str
    download: Callable[[str], bytes | None]
    # For a source that has each sprite a second time, with a shade and a
    # shadow: where those files are. A light theme shows them
    shaded_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class Theme:
    name: str
    label: str
    sprite: str
    sprites: str
    group: str
    source: Source | None
    balls: Source | None = None
    # For a theme whose config names the repository of its sprites: the
    # directory of that repository that holds them
    directory: str = "sprites"
    # The directory of that repository that holds the same sprites with a
    # shade and a shadow, when it has one
    shaded_directory: str | None = None
    # The name of the config file, without .toml, of a theme that shares the
    # config of another theme
    config: str | None = None


@dataclass(frozen=True)
class Generation:
    name: str
    walk: tuple[str, ...]
    fly: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    scale: float
    opacity: float
    speed: float
    segment: float
    contrast: float
    generations: tuple[Generation, ...]
    repository: str | None = None
    commit: str | None = None
    wobble: float = BALL_SETTINGS["wobble"]
    chase: float = BALL_SETTINGS["chase"]
    swap: float = BALL_SETTINGS["swap"]
    balls: tuple[str, ...] = ()


def load_config(path: Path, theme: Theme) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return _parse_config(raw, theme)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ShaderError) as error:
        raise ShaderError(f"{path}: {error}") from error


def _parse_config(raw: dict, theme: Theme) -> Config:
    settings = dict(DEFAULT_SETTINGS)
    if theme.balls is not None:
        settings.update(BALL_SETTINGS)
    source: dict[str, str] = {}
    generations = []
    balls: tuple[str, ...] = ()
    for key, value in raw.items():
        if theme.balls is not None and key == "balls":
            balls = _parse_balls(value)
        elif isinstance(value, dict):
            generations.append(_parse_generation(key, value, theme))
        elif theme.source is None and key in SOURCE_SETTINGS:
            pattern, form = SOURCE_SETTINGS[key]
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise ShaderError(f"{key} must be {form}")
            source[key] = value
        elif key in settings:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
                raise ShaderError(f"{key} must be a number above 0")
            settings[key] = float(value)
        else:
            raise ShaderError(f"unknown setting {key!r}")
    if settings["opacity"] > 1:
        raise ShaderError("opacity must be 1 or less")
    if settings["contrast"] < 1:
        raise ShaderError("contrast must be 1 or more")
    if theme.balls is not None and settings["wobble"] < SHORTEST_WOBBLE:
        raise ShaderError(f"wobble must be {SHORTEST_WOBBLE:g} or more")
    if not generations:
        raise ShaderError(f"no {theme.group} table")
    if theme.source is None:
        for key, (_, form) in SOURCE_SETTINGS.items():
            if key not in source:
                raise ShaderError(f"no {key}: set it to {form}")
    return Config(**settings, generations=tuple(generations), **source, balls=balls)


def _parse_balls(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ShaderError("balls must be a list of item names")
    for position, item in enumerate(value):
        if not isinstance(item, str) or not BALL_NAME.fullmatch(item):
            raise ShaderError(
                f"balls has {item!r}, and an item name has lowercase letters, digits, and hyphens only"
            )
        if item in value[:position]:
            raise ShaderError(f"balls has {item!r} twice")
    return tuple(value)


def _parse_generation(name: str, table: dict, theme: Theme) -> Generation:
    if not GENERATION_NAME.fullmatch(name):
        raise ShaderError(f"{theme.group} name {name!r} can have letters, digits, underscores, and hyphens only")
    lists: dict[str, tuple[str, ...]] = {"walk": (), "fly": ()}
    for key, value in table.items():
        if key not in lists:
            raise ShaderError(f"[{name}]: unknown key {key!r}")
        if not isinstance(value, list):
            raise ShaderError(f"[{name}]: {key} must be a list of {theme.sprite} names")
        for item in value:
            if not isinstance(item, str) or not SPRITE_NAME.fullmatch(item):
                raise ShaderError(
                    f"[{name}]: {key} has {item!r}, and a {theme.sprite} name has letters, digits, and underscores only"
                )
        lists[key] = tuple(value)
    if not lists["walk"] and not lists["fly"]:
        raise ShaderError(f"[{name}]: no {theme.sprites}")
    return Generation(name, lists["walk"], lists["fly"])


@dataclass(frozen=True)
class Platform:
    linear: bool
    y_down: bool


def detect_platform(system: str, shown_config: str | None) -> Platform:
    blending = "native" if system == "darwin" else "linear-corrected"
    for line in (shown_config or "").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "alpha-blending":
            blending = value.strip()
    return Platform(linear=blending != "native", y_down=system == "darwin")


def read_ghostty_config(executables: Sequence[str] | None = None) -> str | None:
    if executables is None:
        executables = [path for path in (shutil.which("ghostty"), GHOSTTY_APP) if path]
    for executable in executables:
        try:
            result = subprocess.run([executable, "+show-config"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return result.stdout
    return None


def fetch_sprites(
    name: str, cache_dir: Path, download: Callable[[str], bytes | None], source: Source
) -> tuple[bytes, ...]:
    """The walk and idle GIFs of a sprite, then its walk and idle GIFs with shadows if the source has those."""
    kinds = ["walk", "idle"] + (["walk_shaded", "idle_shaded"] if source.shaded_urls else [])
    paths = [cache_dir / f"{name}_{kind}.gif" for kind in kinds]
    if all(path.is_file() for path in paths):
        return tuple(path.read_bytes() for path in paths)
    sprites = _download_pair(name, download, source.urls, "")
    if sprites is None:
        raise ShaderError(f"{name}: not in the sprite source, see the names at {source.page}")
    if source.shaded_urls:
        shaded = _download_pair(name, download, source.shaded_urls, " with shadows")
        if shaded is None:
            raise ShaderError(f"{name}: the sprite source has no walk sprite with shadows")
        sprites += shaded
    cache_dir.mkdir(parents=True, exist_ok=True)
    for path, data in zip(paths, sprites):
        write_atomically(path, data)
    return sprites


def _download_pair(
    name: str, download: Callable[[str], bytes | None], urls: Sequence[str], suffix: str
) -> tuple[bytes, bytes] | None:
    for url in urls:
        walk = download(url.format(name=name, kind="walk"))
        if walk is None:
            continue
        idle = download(url.format(name=name, kind="idle"))
        if idle is None:
            raise ShaderError(
                f"{name}: the sprite source has a walk sprite{suffix} but no idle sprite{suffix}"
            )
        for kind, data, decode in (("walk", walk, decode_strip), ("idle", idle, decode_gif)):
            try:
                decode(data)
            except ShaderError as error:
                raise ShaderError(
                    f"{name}: the downloaded {kind} sprite{suffix} is not a usable GIF: {error}"
                ) from error
        return walk, idle
    return None


def fetch_ball(name: str, cache_dir: Path, download: Callable[[str], bytes | None], source: Source) -> bytes:
    path = cache_dir / f"{name}.png"
    if path.is_file():
        return path.read_bytes()
    icon = None
    for url in source.urls:
        icon = download(url.format(name=name))
        if icon is not None:
            break
    if icon is None:
        raise ShaderError(f"{name}: not in the item source, see the names at {source.page}")
    build_ball(name, icon)
    cache_dir.mkdir(parents=True, exist_ok=True)
    write_atomically(path, icon)
    return icon


def download(url: str) -> bytes | None:
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise ShaderError(f"cannot download {url}: HTTP {error.code}") from error
    except (OSError, http.client.HTTPException) as error:
        raise ShaderError(f"cannot download {url}: {str(error) or type(error).__name__}") from error
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ShaderError(f"cannot download {url}: more than {MAX_DOWNLOAD_BYTES} bytes")
    return data


def github_source(
    repository: str, commit: str, directory: str = "sprites", shaded_directory: str | None = None
) -> Source:
    def urls(folder: str) -> tuple[str, ...]:
        return (f"https://api.github.com/repos/{repository}/contents/{folder}/{{name}}/{{kind}}.gif?ref={commit}",)

    return Source(
        commit=commit,
        urls=urls(directory),
        page=f"https://github.com/{repository}/tree/{commit}/{directory}",
        download=gh_download,
        shaded_urls=urls(shaded_directory) if shaded_directory else (),
    )


def resolve_source(theme: Theme, config: Config) -> Source:
    return theme.source or github_source(
        config.repository, config.commit, theme.directory, theme.shaded_directory
    )


def gh_download(
    url: str,
    *,
    executable: str | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> bytes | None:
    file_url = GITHUB_FILE_URL.fullmatch(url)
    if file_url is None:
        raise ShaderError(f"cannot download {url}: gh downloads the files of a repository on api.github.com only")
    gh = executable or shutil.which("gh")
    if gh is None:
        raise SourceUnavailable("gh is not on the PATH: install gh, run gh auth login, then ghostty/apply.sh again")
    result = _run_gh(run, [gh, "api", "-H", "Accept: application/vnd.github.raw", url], url)
    if result.returncode == 0:
        if len(result.stdout) > MAX_DOWNLOAD_BYTES:
            raise ShaderError(f"cannot download {url}: more than {MAX_DOWNLOAD_BYTES} bytes")
        return result.stdout
    if not _gh_found_nothing(result):
        raise ShaderError(f"cannot download {url}: {_gh_reason(result)}")
    repository = file_url.group(1)
    probe = _run_gh(run, [gh, "api", GITHUB_REPOSITORY_URL.format(repository=repository)], url)
    if probe.returncode == 0:
        return None
    if _gh_found_nothing(probe):
        raise SourceUnavailable(f"gh cannot read {repository}: it is private or does not exist")
    raise ShaderError(f"cannot download {url}: {_gh_reason(probe)}")


def _run_gh(
    run: Callable[..., subprocess.CompletedProcess], command: Sequence[str], url: str
) -> subprocess.CompletedProcess:
    try:
        result = run(command, capture_output=True, timeout=GH_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ShaderError(f"cannot download {url}: {str(error) or type(error).__name__}") from error
    if result.returncode == GH_NOT_LOGGED_IN:
        raise SourceUnavailable("gh is not logged in: run gh auth login, then ghostty/apply.sh again")
    return result


def _gh_found_nothing(result: subprocess.CompletedProcess) -> bool:
    return GH_NOT_FOUND in result.stderr.decode(errors="replace")


def _gh_reason(result: subprocess.CompletedProcess) -> str:
    lines = [line.strip() for line in result.stderr.decode(errors="replace").splitlines() if line.strip()]
    return lines[0] if lines else f"gh exited with {result.returncode}"


def write_atomically(path: Path, data: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def decode_gif(data: bytes) -> tuple[int, list[tuple[Pixel, ...]]]:
    """The side of a square GIF, and its frames."""
    side, _, frames = _decode(data, most_cells=1)
    return side, frames


def decode_strip(data: bytes) -> tuple[int, int, list[tuple[Pixel, ...]]]:
    """The side of a cell, the count of cells, and all frames of the first cell, then all frames of the next.

    A walk sprite can hold several square cells side by side in each frame:
    one for each direction of the walk. A square GIF is one cell.
    """
    side, cells, frames = _decode(data, most_cells=MAX_DIRECTIONS)
    if cells * len(frames) > MAX_FRAMES:
        raise ShaderError(f"more than {MAX_FRAMES} frames in {cells} directions together")
    width = side * cells
    return side, cells, [
        tuple(frame[row * width + cell * side + column] for row in range(side) for column in range(side))
        for cell in range(cells)
        for frame in frames
    ]


def _decode(data: bytes, most_cells: int) -> tuple[int, int, list[tuple[Pixel, ...]]]:
    try:
        return _decode_gif(data, most_cells)
    except (IndexError, struct.error) as error:
        raise ShaderError("truncated GIF file") from error


def _decode_gif(data: bytes, most_cells: int) -> tuple[int, int, list[tuple[Pixel, ...]]]:
    """The height of a GIF, how many times as wide it is, and its frames as whole canvases."""
    if data[:6] not in GIF_SIGNATURES:
        raise ShaderError("not a GIF file")
    width, height, flags = struct.unpack_from("<HHB", data, 6)
    if height % 8 or not 0 < height <= MAX_SIDE or width % height or not 0 < width // height <= most_cells:
        raise ShaderError(f"unsupported sprite size {width}x{height}")
    position = 13
    global_table = None
    if flags & GIF_COLOR_TABLE_FLAG:
        size = _color_table_bytes(flags)
        global_table = data[position:position + size]
        position += size

    canvas: list[Pixel] = [None] * (width * height)
    frames = []
    transparent = None
    disposal = 0
    while True:
        block = data[position]
        position += 1
        if block == GIF_TRAILER:
            break
        if block == GIF_EXTENSION:
            label = data[position]
            body, position = _sub_blocks(data, position + 1)
            if label == GIF_GRAPHIC_CONTROL:
                disposal = (body[0] >> 2) & 0x07
                transparent = body[3] if body[0] & GIF_TRANSPARENCY_FLAG else None
            continue
        if block != GIF_IMAGE:
            raise ShaderError("corrupt GIF file")
        if len(frames) == MAX_FRAMES:
            raise ShaderError(f"more than {MAX_FRAMES} frames")

        left, top, frame_width, frame_height, frame_flags = struct.unpack_from("<HHHHB", data, position)
        position += 9
        if frame_flags & GIF_INTERLACE_FLAG:
            raise ShaderError("interlaced GIF frames are not supported")
        if left + frame_width > width or top + frame_height > height:
            raise ShaderError("GIF frame outside the canvas")
        table = global_table
        if frame_flags & GIF_COLOR_TABLE_FLAG:
            size = _color_table_bytes(frame_flags)
            table = data[position:position + size]
            position += size
        if table is None:
            raise ShaderError("GIF frame without a color table")
        min_code_size = data[position]
        compressed, position = _sub_blocks(data, position + 1)
        indexes = _lzw_decode(min_code_size, compressed, frame_width * frame_height)
        if len(indexes) < frame_width * frame_height:
            raise ShaderError("truncated GIF image data")

        before = list(canvas) if disposal == GIF_DISPOSE_TO_PREVIOUS else None
        for row in range(frame_height):
            for column in range(frame_width):
                index = indexes[row * frame_width + column]
                if index != transparent:
                    canvas[(top + row) * width + left + column] = _color(table, index)
        frames.append(tuple(canvas))
        if disposal == GIF_DISPOSE_TO_BACKGROUND:
            for row in range(top, top + frame_height):
                start = row * width + left
                canvas[start:start + frame_width] = [None] * frame_width
        elif before is not None:
            canvas = before
        transparent = None
        disposal = 0

    if not frames:
        raise ShaderError("GIF file without frames")
    return height, width // height, frames


def _color_table_bytes(flags: int) -> int:
    colors = 2 << (flags & 0x07)
    return 3 * colors


def _sub_blocks(data: bytes, position: int) -> tuple[bytes, int]:
    chunks = bytearray()
    while True:
        size = data[position]
        position += 1
        if size == 0:
            return bytes(chunks), position
        chunks += data[position:position + size]
        position += size


def _color(table: bytes, index: int) -> tuple[int, int, int]:
    start = index * 3
    if start + 3 > len(table):
        raise ShaderError("GIF pixel outside its color table")
    return table[start], table[start + 1], table[start + 2]


def _lzw_decode(min_code_size: int, data: bytes, pixel_count: int) -> bytes:
    if not 2 <= min_code_size <= 8:
        raise ShaderError("corrupt GIF image data")
    clear = 1 << min_code_size
    table = [bytes([value]) for value in range(clear)] + [b"", b""]
    code_size = min_code_size + 1
    previous = None
    out = bytearray()
    bits = 0
    bit_count = 0
    for byte in data:
        bits |= byte << bit_count
        bit_count += 8
        while bit_count >= code_size:
            code = bits & ((1 << code_size) - 1)
            bits >>= code_size
            bit_count -= code_size
            if code == clear:
                del table[clear + 2:]
                code_size = min_code_size + 1
                previous = None
                continue
            if code == clear + 1:
                return bytes(out)
            if code < len(table):
                entry = table[code]
            elif code == len(table) and previous is not None:
                entry = previous + previous[:1]
            else:
                raise ShaderError("corrupt GIF image data")
            if previous is not None:
                table.append(previous + entry[:1])
                if len(table) == 1 << code_size and code_size < 12:
                    code_size += 1
            out += entry
            if len(out) >= pixel_count:
                return bytes(out[:pixel_count])
            previous = entry
    return bytes(out)


def decode_png(data: bytes) -> tuple[int, int, list[Pixel]]:
    if data[:len(PNG_SIGNATURE)] != PNG_SIGNATURE:
        raise ShaderError("not a PNG file")
    try:
        return _decode_png(data)
    except (IndexError, struct.error) as error:
        raise ShaderError("truncated PNG file") from error
    except zlib.error as error:
        raise ShaderError("corrupt PNG file") from error


def _decode_png(data: bytes) -> tuple[int, int, list[Pixel]]:
    header = None
    palette = b""
    alpha = b""
    image = bytearray()
    position = len(PNG_SIGNATURE)
    while position < len(data):
        length, kind = struct.unpack_from(">I4s", data, position)
        body = data[position + 8:position + 8 + length]
        if len(body) < length:
            raise ShaderError("truncated PNG file")
        position += length + 12
        if kind == b"IHDR":
            header = _png_header(body)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            alpha = body
        elif kind == b"IDAT":
            image += body
        elif kind == b"IEND":
            break
    if header is None or not image:
        raise ShaderError("truncated PNG file")

    width, height, depth, color_type = header
    bits = depth if color_type == PNG_INDEXED else 32
    stride = (width * bits + 7) // 8
    step = max(bits // 8, 1)
    rows = zlib.decompressobj().decompress(bytes(image), height * (stride + 1))
    colors = [tuple(palette[start:start + 3]) for start in range(0, len(palette) - 2, 3)]
    pixels: list[Pixel] = []
    previous = bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        line = bytearray(rows[start + 1:start + 1 + stride])
        if len(line) < stride:
            raise ShaderError("truncated PNG file")
        _undo_png_filter(rows[start], line, previous, step)
        previous = line
        for column in range(width):
            if color_type == PNG_RGBA:
                red, green, blue, opacity = line[column * 4:column * 4 + 4]
                pixels.append((red, green, blue) if opacity >= OPAQUE_FROM else None)
                continue
            bit = column * depth
            index = (line[bit // 8] >> (8 - depth - bit % 8)) & ((1 << depth) - 1)
            if index >= len(colors):
                raise ShaderError("corrupt PNG file")
            opaque = index >= len(alpha) or alpha[index] >= OPAQUE_FROM
            pixels.append(colors[index] if opaque else None)
    return width, height, pixels


def _png_header(body: bytes) -> tuple[int, int, int, int]:
    width, height, depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", body)
    if interlace or depth not in PNG_BIT_DEPTHS.get(color_type, ()):
        raise ShaderError("unsupported PNG format")
    if not 0 < width <= MAX_ICON_SIDE or not 0 < height <= MAX_ICON_SIDE:
        raise ShaderError(f"unsupported icon size {width}x{height}")
    return width, height, depth, color_type


def _undo_png_filter(filter_type: int, line: bytearray, previous: bytearray, step: int) -> None:
    if filter_type > PNG_FILTER_PAETH:
        raise ShaderError("corrupt PNG file")
    if filter_type == PNG_FILTER_NONE:
        return
    for position in range(len(line)):
        left = line[position - step] if position >= step else 0
        up = previous[position]
        upper_left = previous[position - step] if position >= step else 0
        if filter_type == PNG_FILTER_SUB:
            predicted = left
        elif filter_type == PNG_FILTER_UP:
            predicted = up
        elif filter_type == PNG_FILTER_AVERAGE:
            predicted = (left + up) // 2
        else:
            estimate = left + up - upper_left
            predicted = min((left, up, upper_left), key=lambda candidate: abs(estimate - candidate))
        line[position] = (line[position] + predicted) & 0xFF


def reduce_colors(pixels: Sequence[Pixel], limit: int) -> list[Pixel]:
    counts: dict[Color, int] = {}
    for pixel in pixels:
        if pixel is not None:
            counts[pixel] = counts.get(pixel, 0) + 1
    if len(counts) <= limit:
        return list(pixels)

    groups = [sorted(counts.items())]
    while len(groups) < limit:
        position = max(range(len(groups)), key=lambda index: _widest_channel(groups[index])[0])
        spread, channel = _widest_channel(groups[position])
        if spread == 0:
            break
        group = sorted(groups[position], key=lambda entry: (entry[0][channel], entry[0]))
        cut = _median_pixel(group)
        groups[position:position + 1] = [group[:cut], group[cut:]]

    merged: dict[Color, Color] = {}
    for group in groups:
        total = sum(count for _, count in group)
        mean = tuple(
            (2 * sum(color[channel] * count for color, count in group) + total) // (2 * total)
            for channel in range(3)
        )
        for color, _ in group:
            merged[color] = mean
    return [None if pixel is None else merged[pixel] for pixel in pixels]


def _widest_channel(group: Sequence[tuple[Color, int]]) -> tuple[int, int]:
    spreads = []
    for channel in range(3):
        values = [color[channel] for color, _ in group]
        spreads.append(max(values) - min(values))
    spread = max(spreads)
    return spread, spreads.index(spread)


def _median_pixel(group: Sequence[tuple[Color, int]]) -> int:
    half = sum(count for _, count in group) / 2
    running = 0
    for position, (_, count) in enumerate(group, start=1):
        running += count
        if running >= half:
            return min(position, len(group) - 1)
    return len(group) - 1


@dataclass(frozen=True)
class Ball:
    pixels: tuple[int, ...]
    palette: tuple[Color, ...]
    box: tuple[int, int, int, int]


def build_ball(name: str, png: bytes) -> Ball:
    try:
        width, _, decoded = decode_png(png)
    except ShaderError as error:
        raise ShaderError(f"{name}: {error}") from error
    opaque = [(index % width, index // width) for index, pixel in enumerate(decoded) if pixel is not None]
    if not opaque:
        raise ShaderError(f"{name}: icon without pixels")
    left, right, top, bottom = _bounds(opaque)
    first_column = (BALL_CELL - (right - left + 1)) // 2
    first_row = (BALL_CELL - (bottom - top + 1)) // 2

    reduced = reduce_colors(decoded, MAX_COLORS)
    colors: dict[Color, int] = {}
    cell = [0] * (BALL_CELL * BALL_CELL)
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            pixel = reduced[y * width + x]
            if pixel is not None:
                index = colors.setdefault(pixel, len(colors) + 1)
                cell[(first_row + y - top) * BALL_CELL + first_column + x - left] = index
    box = (first_column, first_column + right - left, first_row, first_row + bottom - top)
    return Ball(tuple(cell), tuple(colors), box)


@dataclass(frozen=True)
class Species:
    """The frames of a sprite as palette indexes.

    A sprite that turns has `directions` walks, at equal steps from a walk
    toward the viewer to a walk away. With an odd count, the middle one is a
    walk to the right. `walk` holds all frames of the first direction, then
    all frames of the next. Each of them walks to the right, as the frames of
    a sprite with one direction do.
    """

    side: int
    walk: tuple[tuple[int, ...], ...]
    idle: tuple[tuple[int, ...], ...]
    palette: tuple[Color | None, ...]
    directions: int = 1
    # For a sprite that also has pictures with a shade and a shadow: the
    # color of each index in those pictures. A light theme shows them. An
    # index is one pair of a flat color and a color with shadows, and None
    # in a palette is a pixel that its pictures do not have
    shaded: tuple[Color | None, ...] | None = None


def build_species(
    name: str,
    walk_gif: bytes,
    idle_gif: bytes,
    shaded_walk_gif: bytes | None = None,
    shaded_idle_gif: bytes | None = None,
) -> Species:
    colors: dict[tuple[Pixel, Pixel], int] = {}
    sides = []
    animations = []
    directions = 1
    for kind, data, shaded_data in (("walk", walk_gif, shaded_walk_gif), ("idle", idle_gif, shaded_idle_gif)):
        shape = _decode_animation(name, f"{kind} sprite", kind, data)
        shaded_shape = shape
        if shaded_data is not None:
            shaded_shape = _decode_animation(name, f"{kind} sprite with shadows", kind, shaded_data)
            if (shaded_shape[0], shaded_shape[1], len(shaded_shape[2])) != (shape[0], shape[1], len(shape[2])):
                raise ShaderError(
                    f"{name}: the {kind} sprite with shadows does not have the size, the directions "
                    f"and the frames of the {kind} sprite"
                )
        side, cells, frames = shape
        if kind == "walk":
            directions = cells
        sides.append(side)
        animations.append(tuple(
            tuple(
                0 if pair == (None, None) else colors.setdefault(pair, len(colors) + 1)
                for pair in zip(frame, shaded_frame)
            )
            for frame, shaded_frame in zip(frames, shaded_shape[2])
        ))
    if sides[0] != sides[1]:
        walk = "the walk sprite" if directions == 1 else "a cell of the walk sprite"
        raise ShaderError(f"{name}: {walk} is {sides[0]} pixels wide and the idle sprite is {sides[1]}")
    if len(colors) > MAX_COLORS:
        raise ShaderError(f"{name}: {len(colors)} colors, a sprite can have {MAX_COLORS}")
    has_shadows = shaded_walk_gif is not None or shaded_idle_gif is not None
    return Species(
        sides[0],
        animations[0],
        animations[1],
        tuple(flat for flat, _ in colors),
        directions,
        tuple(shaded for _, shaded in colors) if has_shadows else None,
    )


def _decode_animation(name: str, label: str, kind: str, data: bytes) -> tuple[int, int, list[tuple[Pixel, ...]]]:
    """The side of a cell, the count of directions, and the frames of a walk or an idle GIF."""
    try:
        if kind == "walk":
            return decode_strip(data)
        side, frames = decode_gif(data)
        return side, 1, frames
    except ShaderError as error:
        raise ShaderError(f"{name}: {label}: {error}") from error


def pack_pixels(pixels: Sequence[int]) -> list[int]:
    words = []
    for start in range(0, len(pixels), 8):
        word = 0
        for offset, value in enumerate(pixels[start:start + 8]):
            word |= value << (4 * offset)
        words.append(word)
    return words


SHADER_TEMPLATE = """// Generated by ghostty/{theme}_shader.py from ghostty/{config}.toml. Do not edit.
const int SPECIES = {species};
const int SPRITES = {sprites};
const int WALKERS = {walkers};
const int FRAMES = {frames};
const float SCALE = {scale};
const float OPACITY = {opacity};
const float SPEED = {speed};
const float SEGMENT = {segment};
const float MIN_TEXT_CONTRAST = {contrast};
const bool LINEAR = {linear};
const bool Y_DOWN = {y_down};

const float FRAMES_PER_SECOND = 8.0;
const float FLY_SPEED_FACTOR = 1.5;
const float HOVER_AMPLITUDE = 2.0;
const float HOVER_RATE = 2.4;
const float HOVER_PHASE = 1.7;
const float SHORTEST_SEGMENT_FACTOR = 0.75;
const float SEGMENT_FACTOR_SPREAD = 0.5;
const float LONGEST_WALK_SHARE = 0.9;
const float BACKGROUND_MATCH = 0.02;
const float BACKGROUND_MISMATCH = 0.08;
const float TURN_SECONDS = 0.4;
const float PI = 3.14159265;
{ball_constants}
const int SPECIES_OF[SPRITES] = int[SPRITES]({species_of});
const int SIDE[SPECIES] = int[SPECIES]({sides});
const int FIRST_FRAME[SPECIES] = int[SPECIES]({first_frames});
// A species has the frames of its walk once for each of its directions, then
// its idle frames. WALK_FRAMES counts the walk frames of one direction
const int DIRECTIONS[SPECIES] = int[SPECIES]({directions});
const int WALK_FRAMES[SPECIES] = int[SPECIES]({walk_frames});
const int IDLE_FRAMES[SPECIES] = int[SPECIES]({idle_frames});

const vec3 PAL[SPECIES * 16] = vec3[SPECIES * 16](
{palette}
);
{shaded_palette}
const ivec4 FRAME_BOX[FRAMES] = ivec4[FRAMES](
{frame_boxes}
);
const int FIRST_PIXEL[FRAMES] = int[FRAMES]({first_pixels});
const uvec4 PIX[{quads}] = uvec4[{quads}](
{pixels}
);
{ball_data}
uint pcgHash(uint value) {{
    uint state = value * 747796405u + 2891336453u;
    uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
    return (word >> 22u) ^ word;
}}

float random(uint seed) {{
    return float(pcgHash(seed) >> 8u) * (1.0 / 16777216.0);
}}

vec2 waypoint(uint sprite, uint leg, vec2 range) {{
    uint seed = sprite * 0x9E3779B9u + leg * 0x85EBCA6Bu + 0x27D4EB2Fu;
    return vec2(random(seed), random(seed ^ 0xC2B2AE35u)) * range;
}}

uint paletteIndex(int species, int frame, int x, int y) {{
    int stored = FIRST_FRAME[species] + frame;
    ivec4 box = FRAME_BOX[stored];
    if (x < box.x || x > box.y || y < box.z || y > box.w) return 0u;
    int pixel = FIRST_PIXEL[stored] + (y - box.z) * (box.y - box.x + 1) + x - box.x;
    int word = pixel >> 3;
    return (PIX[word >> 2][word & 3] >> uint((pixel & 7) * 4)) & 15u;
}}

vec3 toLinear(vec3 color) {{
    color = max(color, vec3(0.0));
    return mix(color / 12.92, pow((color + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), color));
}}

vec3 toEncoded(vec3 color) {{
    color = max(color, vec3(0.0));
    return mix(color * 12.92, 1.055 * pow(color, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), color));
}}

float luminance(vec3 linearColor) {{
    return dot(linearColor, vec3(0.2126, 0.7152, 0.0722));
}}

// Darken a color behind text, and keep its hue, until the default text has a
// contrast of MIN_TEXT_CONTRAST against it. In a light theme the text is
// darker than the background, and the color stays as it is.
vec3 keepTextReadable(vec3 linearColor) {{
    float text = luminance(toLinear(iForegroundColor));
    if (text <= luminance(toLinear(iBackgroundColor))) return linearColor;
    float brightest = max((text + 0.05) / MIN_TEXT_CONTRAST - 0.05, 0.0);
    float backdrop = luminance(linearColor);
    return backdrop > brightest ? linearColor * (brightest / backdrop) : linearColor;
}}
{light_theme}{ball_functions}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {{
    vec4 terminal = texture(iChannel0, fragCoord / iResolution.xy);
    fragColor = terminal;

    vec3 shown = LINEAR ? toEncoded(terminal.rgb) : terminal.rgb;
    float distanceFromBackground = distance(shown, iBackgroundColor);
    float onBackground = 1.0 - smoothstep(BACKGROUND_MATCH, BACKGROUND_MISMATCH, distanceFromBackground);
    if (onBackground <= 0.0) return;
{ball_draw}
    for (int sprite = 0; sprite < SPRITES; sprite++) {{
        uint id = uint(sprite);
        bool flies = sprite >= WALKERS;
        int species = SPECIES_OF[sprite];
        int side = SIDE[species];
        vec2 range = max(iResolution.xy - vec2(float(side) * SCALE), vec2(1.0));

        float segment = SEGMENT * (SHORTEST_SEGMENT_FACTOR + SEGMENT_FACTOR_SPREAD * random(id * 31u + 7u));
        float legs = iTime / segment + random(id * 17u + 3u);
{chaser_clock}        float leg = floor(legs);
        float progress = legs - leg;
        vec2 from = waypoint(id, uint(leg), range);
        vec2 to = waypoint(id, uint(leg) + 1u, range);
{chaser_path}        float speed = SPEED * SCALE * (flies ? FLY_SPEED_FACTOR : 1.0);
        float walkShare = min(distance(from, to) / (speed * segment), LONGEST_WALK_SHARE);
        vec2 position = mix(from, to, clamp(progress / max(walkShare, 0.0001), 0.0, 1.0));
        if (flies) position.y += sin(iTime * HOVER_RATE + float(sprite) * HOVER_PHASE) * HOVER_AMPLITUDE * SCALE;

        vec2 local = (fragCoord - floor(position)) / SCALE;
        if (local.x < 0.0 || local.y < 0.0 || local.x >= float(side) || local.y >= float(side)) continue;

        bool walks = progress < walkShare;
        int turns = DIRECTIONS[species];
        int walkFrames = WALK_FRAMES[species];
        int tick = int(floor(iTime * FRAMES_PER_SECOND));
        // A species with several directions faces where it walks: direction 0
        // comes toward the viewer and the last one goes away, at equal steps.
        // It turns there one direction at a time when the walk starts, and
        // back toward the viewer after it arrives. Its frames walk to the
        // right, so the mirror below serves a walk to the left
        int direction = 0;
        if (turns > 1) {{
            vec2 way = to - from;
            float down = Y_DOWN ? way.y : -way.y;
            float heading = way == vec2(0.0) ? 0.0 : atan(abs(way.x), down);
            float since = progress * segment;
            float turned = clamp(since / TURN_SECONDS, 0.0, 1.0)
                * (1.0 - clamp((since - walkShare * segment) / TURN_SECONDS, 0.0, 1.0));
            direction = int(floor(heading / PI * float(turns - 1) * turned + 0.5));
        }}
        int frame = walks || direction > 0
            ? direction * walkFrames + (walks ? tick % walkFrames : 0)
            : turns * walkFrames + tick % IDLE_FRAMES[species];
        int x = int(local.x);
        int y = Y_DOWN ? int(local.y) : side - 1 - int(local.y);
        if (to.x < from.x) x = side - 1 - x;
        uint index = paletteIndex(species, frame, x, y);
        if (index == 0u) continue;
{pick_color}
        vec3 blended = keepTextReadable(toLinear(mix(shown, {color}, OPACITY * onBackground)));
        fragColor.rgb = LINEAR ? blended : toEncoded(blended);
    }}
}}
"""


# The parts of a shader that has a sprite with shadows. A light theme shows
# the pictures with a shade and a shadow, and a dark theme the flat ones: a
# shade does not show well on a dark background, and a shadow is lighter than
# such a background. Both sets of pictures share the pixels of PIX
SHADED_PALETTE = """
// The colors of the same indexes in the pictures with a shade and a shadow,
// which a light theme shows. A negative color, here or in PAL, is a pixel
// that the pictures of that palette do not have
const vec3 SHADED[SPECIES * 16] = vec3[SPECIES * 16](
{shaded}
);
"""

LIGHT_THEME = """
// A light theme: its default text is not brighter than its background, as in
// keepTextReadable
bool lightTheme() {
    return luminance(toLinear(iForegroundColor)) <= luminance(toLinear(iBackgroundColor));
}
"""

PICK_COLOR = """        vec3 color = lightTheme() ? SHADED[species * 16 + int(index)] : PAL[species * 16 + int(index)];
        if (color.r < 0.0) continue;
"""

NO_SHADOWS = {
    "shaded_palette": "",
    "light_theme": "",
    "pick_color": "",
    "color": "PAL[species * 16 + int(index)]",
}

BALL_CONSTANTS = """
const int BALLS = {balls};
const int KICKERS = {kickers};
const float WOBBLE = {wobble};
const float CHASE = {chase};
const int SCENE_CHANGES = {scene_changes};
const float WOBBLE_START = {wobble_start};
const float CHASE_START = {chase_start};
const uint BALL_SEED = {seed}u;
const int BLOCK_LEFT = {block_left};
const int BLOCK_TOP = {block_top};
const int BLOCK_WIDTH = {block_width};
const int BLOCK_HEIGHT = {block_height};
const int BALL_WORDS = {ball_words};
const vec4 SHARED_BOX = {shared_box};
const vec4 CHASER_BOX[KICKERS] = vec4[KICKERS]({chaser_boxes});

const float BALL_CELL = 32.0;
const float SWINGS = 3.0;
const float SWING = 0.7;
const float SWING_MOVING_SHARE = 0.6;
const float SWING_ANGLE = 0.32;
const float BLINK = 0.2;
const float ROLL_SPEED_FACTOR = 2.5;
const float SHORTEST_ROLL = 0.35;
const float SEAT_GAP = 2.0;
const float PART_GAP = 0.75;
const float PART_GAP_SHARE = 0.4;
const float RIM = 0.5;
const float RIM_SHARE = 0.2;
"""

BALL_DATA = """
const int BALL_ORDER[BALLS] = int[BALLS]({order});
const int BALL_PLACE[BALLS] = int[BALLS]({place});

const vec4 BALL_BOX[BALLS] = vec4[BALLS](
{boxes}
);

const vec3 BALL_PAL[BALLS * 16] = vec3[BALLS * 16](
{palette}
);

const uint BALL_PIX[BALLS * BALL_WORDS] = uint[BALLS * BALL_WORDS](
{pixels}
);
"""

BALL_FUNCTIONS = """
int ballChanges() {
    return int(floor((iTime + WOBBLE_START - SWINGS * SWING) / WOBBLE)) + 1;
}

float sinceBallChange() {
    return mod(iTime + WOBBLE_START - SWINGS * SWING, WOBBLE);
}

int kickedKind(int scene, int kicker) {
    int first = int(pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0x51u) % uint(BALLS));
    if (kicker == 0 || BALLS < 2) return first;
    int other = int(pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0xA7u) % uint(max(BALLS - 1, 1)));
    return other >= first ? other + 1 : other;
}

int wobblingKind(int changes) {
    int scene = changes / SCENE_CHANGES;
    int left = BALLS - KICKERS;
    if (left < 1) return kickedKind(scene, 0);
    int place = changes % left;
    int a = BALL_PLACE[kickedKind(scene, 0)];
    int b = BALL_PLACE[kickedKind(scene, KICKERS - 1)];
    if (place >= min(a, b)) place++;
    if (KICKERS > 1 && place >= max(a, b)) place++;
    return BALL_ORDER[place];
}

vec2 ballSpot(int part, uint seed) {
    float cell = BALL_CELL * SCALE;
    vec2 range = max(iResolution.xy - vec2(cell), vec2(1.0));
    vec2 unit = vec2(random(seed), random(seed ^ 0xC2B2AE35u));
    bool wide = range.x >= range.y;
    float along = wide ? range.x : range.y;
    float across = wide ? range.y : range.x;
    float size = along / float(KICKERS + 1);
    float gap = min(cell * PART_GAP, size * PART_GAP_SHARE);
    float rim = min(cell * RIM, size * RIM_SHARE);
    float crossRim = min(cell * RIM, across * RIM_SHARE);
    int place = (wide || !Y_DOWN) ? part : KICKERS - part;
    float start = float(place) * size + (place == 0 ? rim : gap);
    float end = float(place + 1) * size - (place == KICKERS ? rim : gap);
    float a = start + unit.x * max(end - start, 0.0);
    float c = crossRim + unit.y * max(across - 2.0 * crossRim, 0.0);
    return wide ? vec2(a, c) : vec2(c, a);
}

vec2 wobblingSpot(int scene) {
    return ballSpot(0, pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0x1F3Du));
}

vec2 kickSpot(uint index, int kicker) {
    return ballSpot(kicker + 1, pcgHash(index * 0x27D4EB2Fu + BALL_SEED + 0x165667B1u + uint(kicker) * 0x9E3779B1u));
}

vec2 chaseSeat(uint index, vec2 range, int kicker) {
    vec2 spot = kickSpot(index, kicker);
    float away = kickSpot(index + 1u, kicker).x >= spot.x ? -1.0 : 1.0;
    float side = float(SIDE[SPECIES_OF[kicker]]);
    vec4 body = CHASER_BOX[kicker];
    float reach = (SHARED_BOX.y - SHARED_BOX.x + body.y - body.x) * 0.5 + 1.0 + SEAT_GAP;
    float ballCentre = spot.x + (SHARED_BOX.x + SHARED_BOX.y + 1.0) * 0.5 * SCALE;
    float bodyCentre = (body.x + body.y + 1.0) * 0.5 * SCALE;
    float ballFloor = BALL_CELL - 1.0 - SHARED_BOX.w;
    float bodyFloor = side - 1.0 - body.w;
    float lift = Y_DOWN ? BALL_CELL - ballFloor - side + bodyFloor : ballFloor - bodyFloor;
    return clamp(vec2(ballCentre + away * reach * SCALE - bodyCentre, spot.y + lift * SCALE), vec2(0.0), range);
}

float chaseLegs(int kicker) {
    return (iTime + CHASE_START) / CHASE + random(uint(kicker) * 17u + 3u);
}

float kickTime(uint leg, vec2 range, int kicker) {
    float speed = SPEED * SCALE * (kicker < WALKERS ? 1.0 : FLY_SPEED_FACTOR);
    float span = distance(chaseSeat(leg, range, kicker), chaseSeat(leg + 1u, range, kicker));
    float walkShare = min(span / (speed * CHASE), LONGEST_WALK_SHARE);
    return (float(leg) - random(uint(kicker) * 17u + 3u) + walkShare) * CHASE - CHASE_START;
}

vec3 rollFrom(uint index, float elapsed, float untilNextKick, int kicker) {
    vec2 start = kickSpot(index, kicker);
    vec2 end = kickSpot(index + 1u, kicker);
    float span = distance(start, end);
    float duration = min(max(span / (SPEED * SCALE * ROLL_SPEED_FACTOR), SHORTEST_ROLL), untilNextKick);
    float progress = clamp(elapsed / duration, 0.0, 1.0);
    float eased = 1.0 - (1.0 - progress) * (1.0 - progress);
    float turns = max(floor(span / (PI * (SHARED_BOX.y - SHARED_BOX.x + 1.0) * SCALE) + 0.5), 1.0);
    return vec3(mix(start, end, eased), (end.x >= start.x ? 1.0 : -1.0) * turns * 2.0 * PI * eased);
}

vec3 kickedBall(int kicker) {
    vec2 range = max(iResolution.xy - vec2(float(SIDE[SPECIES_OF[kicker]]) * SCALE), vec2(1.0));
    uint leg = uint(floor(chaseLegs(kicker)));
    float kicked = kickTime(leg, range, kicker);
    if (iTime >= kicked) {
        return rollFrom(leg + 1u, iTime - kicked, kickTime(leg + 1u, range, kicker) - kicked, kicker);
    }
    float before = kickTime(leg - 1u, range, kicker);
    return rollFrom(leg, iTime - before, kicked - before, kicker);
}

float wobbleAngle() {
    float swing = mod(iTime + WOBBLE_START, WOBBLE) / SWING;
    float part = fract(swing) / SWING_MOVING_SHARE;
    return swing < SWINGS && part < 1.0 ? SWING_ANGLE * sin(part * 2.0 * PI) : 0.0;
}

float wobblingBlink() {
    float since = sinceBallChange();
    return smoothstep(0.0, BLINK, min(since, WOBBLE - since));
}

float kickedBlink() {
    float since = sinceBallChange();
    bool changed = since < WOBBLE * 0.5;
    if ((ballChanges() + (changed ? 0 : 1)) % SCENE_CHANGES != 0) return 1.0;
    return smoothstep(0.0, BLINK, changed ? since : WOBBLE - since);
}

uint ballIndex(int kind, int x, int y) {
    x -= BLOCK_LEFT;
    y -= BLOCK_TOP;
    if (x < 0 || y < 0 || x >= BLOCK_WIDTH || y >= BLOCK_HEIGHT) return 0u;
    int pixel = y * BLOCK_WIDTH + x;
    return (BALL_PIX[kind * BALL_WORDS + (pixel >> 3)] >> uint((pixel & 7) * 4)) & 15u;
}

vec4 ballTexel(int ball, vec2 fragCoord) {
    bool kicked = ball > 0;
    int changes = ballChanges();
    int scene = changes / SCENE_CHANGES;
    vec3 state = kicked ? kickedBall(ball - 1) : vec3(wobblingSpot(scene), wobbleAngle());
    vec2 local = (fragCoord - floor(state.xy)) / SCALE;
    if (local.x < 0.0 || local.y < 0.0 || local.x >= BALL_CELL || local.y >= BALL_CELL) return vec4(0.0);
    int kind = kicked ? kickedKind(scene, ball - 1) : wobblingKind(changes);
    vec4 box = BALL_BOX[kind];
    vec2 pivot = kicked ? vec2(BALL_CELL * 0.5) : vec2((box.x + box.y + 1.0) * 0.5, box.w + 1.0);
    vec2 arm = vec2(local.x, Y_DOWN ? local.y : BALL_CELL - local.y) - pivot;
    float c = cos(state.z);
    float s = sin(state.z);
    vec2 source = pivot + vec2(arm.x * c + arm.y * s, arm.y * c - arm.x * s);
    uint index = ballIndex(kind, int(floor(source.x)), int(floor(source.y)));
    if (index == 0u) return vec4(0.0);
    return vec4(BALL_PAL[kind * 16 + int(index)], kicked ? kickedBlink() : wobblingBlink());
}
"""

BALL_DRAW = """
    for (int ball = 0; ball <= KICKERS; ball++) {
        vec4 texel = ballTexel(ball, fragCoord);
        if (texel.a <= 0.0) continue;
        vec3 blended = keepTextReadable(toLinear(mix(shown, texel.rgb, OPACITY * onBackground * texel.a)));
        fragColor.rgb = LINEAR ? blended : toEncoded(blended);
    }
"""

CHASER_CLOCK = """        if (sprite < KICKERS) {
            segment = CHASE;
            legs = chaseLegs(sprite);
        }
"""

CHASER_PATH = """        if (sprite < KICKERS) {
            from = chaseSeat(uint(leg), range, sprite);
            to = chaseSeat(uint(leg) + 1u, range, sprite);
        }
"""

NO_BALLS = {
    "ball_constants": "",
    "ball_data": "",
    "ball_functions": "",
    "ball_draw": "",
    "chaser_clock": "",
    "chaser_path": "",
}

Box = tuple[int, int, int, int]


def ball_order(generation: str, names: Sequence[str]) -> list[int]:
    keys = [hashlib.sha256(f"{generation}:{name}".encode()).digest() for name in names]
    return sorted(range(len(names)), key=lambda index: (keys[index], index))


def idle_box(species: Species) -> Box:
    side = species.side
    opaque = [(index % side, index // side) for frame in species.idle for index, value in enumerate(frame) if value]
    return _bounds(opaque) if opaque else (0, side - 1, 0, side - 1)


def _bounds(points: Sequence[tuple[int, int]]) -> Box:
    columns = [x for x, _ in points]
    rows = [y for _, y in points]
    return min(columns), max(columns), min(rows), max(rows)


def crop(frame: Sequence[int], side: int) -> tuple[Box, tuple[int, ...]]:
    opaque = [(index % side, index // side) for index, value in enumerate(frame) if value]
    left, right, top, bottom = _bounds(opaque) if opaque else (0, -1, 0, -1)
    return (left, right, top, bottom), tuple(
        frame[y * side + x] for y in range(top, bottom + 1) for x in range(left, right + 1)
    )


def store_frames(species: Iterable[Species]) -> tuple[list[int], list[tuple[Box, int]], list[int]]:
    first_frames: list[int] = []
    boxes_and_first_pixels: list[tuple[Box, int]] = []
    pixels: list[int] = []
    first_frame_of: dict[tuple[tuple[Box, int], ...], int] = {}
    first_pixel_of: dict[tuple[int, ...], int] = {}
    for entry in species:
        frames = []
        for frame in entry.walk + entry.idle:
            box, picture = crop(frame, entry.side)
            if picture not in first_pixel_of:
                first_pixel_of[picture] = len(pixels)
                pixels.extend(picture)
            frames.append((box, first_pixel_of[picture]))
        if tuple(frames) not in first_frame_of:
            first_frame_of[tuple(frames)] = len(boxes_and_first_pixels)
            boxes_and_first_pixels.extend(frames)
        first_frames.append(first_frame_of[tuple(frames)])
    return first_frames, boxes_and_first_pixels, pixels


def _render_balls(
    generation: Generation, kickers: Sequence[Species], config: Config, balls: Mapping[str, Ball]
) -> dict[str, str]:
    kinds = [balls[name] for name in config.balls]
    left = min(kind.box[0] for kind in kinds)
    right = max(kind.box[1] for kind in kinds)
    top = min(kind.box[2] for kind in kinds)
    bottom = max(kind.box[3] for kind in kinds)
    palette: list[Color] = []
    words: list[int] = []
    for kind in kinds:
        palette += [(0, 0, 0), *kind.palette, *[(0, 0, 0)] * (MAX_COLORS - len(kind.palette))]
        block = [kind.pixels[y * BALL_CELL + x] for y in range(top, bottom + 1) for x in range(left, right + 1)]
        words += pack_pixels(block)
    seed = zlib.crc32(generation.name.encode())
    order = ball_order(generation.name, config.balls)
    constants = BALL_CONSTANTS.format(
        balls=len(kinds),
        kickers=len(kickers),
        wobble=repr(config.wobble),
        chase=repr(config.chase),
        scene_changes=max(1, int(config.swap / config.wobble + 0.5)),
        wobble_start=repr(round(seed % 1000 / 1000 * config.wobble, 4)),
        chase_start=repr(2 * config.chase),
        seed=seed,
        block_left=left,
        block_top=top,
        block_width=right - left + 1,
        block_height=bottom - top + 1,
        ball_words=len(words) // len(kinds),
        shared_box=_glsl_box((left, right, top, bottom)),
        chaser_boxes=", ".join(_glsl_box(idle_box(kicker)) for kicker in kickers),
    )
    data = BALL_DATA.format(
        order=_glsl_list(order),
        place=_glsl_list(order.index(kind) for kind in range(len(kinds))),
        boxes=",\n".join(f"    {_glsl_box(kind.box)}" for kind in kinds),
        palette=_glsl_colors(palette),
        pixels=_glsl_words(words),
    )
    return {
        "ball_constants": constants,
        "ball_data": data,
        "ball_functions": BALL_FUNCTIONS,
        "ball_draw": BALL_DRAW,
        "chaser_clock": CHASER_CLOCK,
        "chaser_path": CHASER_PATH,
    }


def render_shader(
    generation: Generation,
    species: Mapping[str, Species],
    config: Config,
    platform: Platform,
    theme: Theme,
    balls: Mapping[str, Ball] | None = None,
) -> str:
    sprites = generation.walk + generation.fly
    names = list(dict.fromkeys(sprites))
    first_frames, frames, pixels = store_frames(species[name] for name in names)
    words = pack_pixels(pixels or [0])
    words += [0] * (-len(words) % 4)
    palette: list[Color | None] = []
    shaded: list[Color | None] = []
    for name in names:
        entry = species[name]
        unused = [(0, 0, 0)] * (MAX_COLORS - len(entry.palette))
        palette += [(0, 0, 0), *entry.palette, *unused]
        shaded += [(0, 0, 0), *(entry.shaded or entry.palette), *unused]
    shadow_parts = NO_SHADOWS
    if any(species[name].shaded not in (None, species[name].palette) for name in names):
        shadow_parts = {
            "shaded_palette": SHADED_PALETTE.format(shaded=_glsl_colors(shaded)),
            "light_theme": LIGHT_THEME,
            "pick_color": PICK_COLOR,
            "color": "color",
        }
    ball_parts = NO_BALLS
    if config.balls:
        ball_parts = _render_balls(generation, [species[name] for name in sprites[:2]], config, balls or {})
    return SHADER_TEMPLATE.format(
        **ball_parts,
        **shadow_parts,
        theme=theme.name,
        config=theme.config or theme.name,
        species=len(names),
        sprites=len(sprites),
        walkers=len(generation.walk),
        frames=len(frames),
        scale=repr(config.scale),
        opacity=repr(config.opacity),
        speed=repr(config.speed),
        segment=repr(config.segment),
        contrast=repr(config.contrast),
        linear=str(platform.linear).lower(),
        y_down=str(platform.y_down).lower(),
        species_of=_glsl_list(names.index(name) for name in sprites),
        sides=_glsl_list(species[name].side for name in names),
        first_frames=_glsl_list(first_frames),
        directions=_glsl_list(species[name].directions for name in names),
        walk_frames=_glsl_list(len(species[name].walk) // species[name].directions for name in names),
        idle_frames=_glsl_list(len(species[name].idle) for name in names),
        palette=_glsl_colors(palette),
        frame_boxes=",\n".join("    ivec4({}, {}, {}, {})".format(*box) for box, _ in frames),
        first_pixels=_glsl_list(first_pixel for _, first_pixel in frames),
        quads=len(words) // 4,
        pixels=_glsl_quads(words),
    )


def _glsl_list(values: Iterable[int]) -> str:
    return ", ".join(str(value) for value in values)


def _glsl_colors(colors: Iterable[Color | None]) -> str:
    """One vec3 a line. A pixel that a palette does not have is a negative color."""
    return ",\n".join(
        "    vec3({:.4f}, {:.4f}, {:.4f})".format(*((-1.0,) * 3 if color is None else (part / 255 for part in color)))
        for color in colors
    )


def _glsl_words(words: Sequence[int]) -> str:
    rows = [", ".join(f"0x{word:08X}u" for word in words[start:start + 8]) for start in range(0, len(words), 8)]
    return ",\n".join(f"    {row}" for row in rows)


def _glsl_quads(words: Sequence[int]) -> str:
    quads = [words[start:start + 4] for start in range(0, len(words), 4)]
    return ",\n".join("    uvec4({})".format(", ".join(f"0x{word:08X}u" for word in quad)) for quad in quads)


def _glsl_box(box: Box) -> str:
    return "vec4({:.1f}, {:.1f}, {:.1f}, {:.1f})".format(*box)


def write_shaders(shaders: Mapping[str, str], out_dir: Path, theme: Theme) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {f"{theme.name}-{name}.glsl": shader for name, shader in shaders.items()}
    for file_name, shader in files.items():
        write_atomically(out_dir / file_name, shader.encode())
    for path in out_dir.glob(f"{theme.name}-*.glsl"):
        if path.name not in files:
            path.unlink()
    link = out_dir / f"{theme.name}.glsl"
    if not link.exists():
        link.unlink(missing_ok=True)
        link.symlink_to(next(iter(files)))


def default_cache_dir(theme: Theme, commit: str) -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache_home) / "dotfiles" / f"{theme.name}-sprites" / commit


def default_ball_cache_dir(theme: Theme, commit: str) -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache_home) / "dotfiles" / f"{theme.name}-items" / commit


def main(
    argv: Sequence[str] | None,
    theme: Theme,
    *,
    download: Callable[[str], bytes | None] | None = None,
    shown_config: Callable[[], str | None] = read_ghostty_config,
) -> int:
    parser = argparse.ArgumentParser(description=f"Generate the {theme.label} background shaders of Ghostty.")
    parser.add_argument(
        "--config", type=Path, default=Path(__file__).with_name(f"{theme.config or theme.name}.toml")
    )
    parser.add_argument("--out-dir", type=Path, default=Path.home() / ".config" / "ghostty" / "shaders")
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--ball-cache-dir", type=Path)
    arguments = parser.parse_args(argv)
    try:
        config = load_config(arguments.config, theme)
        source = resolve_source(theme, config)
        fetch = download or source.download
        cache_dir = arguments.cache_dir or default_cache_dir(theme, source.commit)
        platform = detect_platform(sys.platform, shown_config())
        names = list(dict.fromkeys(
            name for generation in config.generations for name in generation.walk + generation.fly
        ))
        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
            sprite_jobs = pool.map(lambda name: fetch_sprites(name, cache_dir, fetch, source), names)
            icon_jobs: Iterable[bytes] = ()
            if config.balls:
                ball_fetch = download or theme.balls.download
                ball_cache_dir = arguments.ball_cache_dir or default_ball_cache_dir(theme, theme.balls.commit)
                icon_jobs = pool.map(
                    lambda name: fetch_ball(name, ball_cache_dir, ball_fetch, theme.balls), config.balls
                )
            sprites = list(sprite_jobs)
            icons = list(icon_jobs)
        species = {name: build_species(name, *gifs) for name, gifs in zip(names, sprites)}
        balls = {name: build_ball(name, icon) for name, icon in zip(config.balls, icons)}
        shaders = {
            generation.name: render_shader(generation, species, config, platform, theme, balls)
            for generation in config.generations
        }
        write_shaders(shaders, arguments.out_dir, theme)
    except SourceUnavailable as error:
        print(
            f"Skipped the {theme.label} shaders: {error}. "
            f"If {config.repository} is not your repository, you cannot read it: "
            f"to use your own sprites, set repository and commit in {arguments.config}"
        )
        return SKIPPED
    except (ShaderError, OSError) as error:
        print(f"{theme.name}_shader: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(shaders)} {theme.label} shaders to {arguments.out_dir}")
    return 0
