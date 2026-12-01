#!/usr/bin/env python3
import os
import re
import shutil
import struct
import subprocess
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

MAX_SIDE = 96
MAX_COLORS = 15
DEFAULT_SETTINGS = {"scale": 3.0, "opacity": 0.6, "speed": 24.0, "segment": 24.0}
POKEMON_NAME = re.compile(r"[A-Za-z0-9_]+")
GROUP_NAME = re.compile(r"[A-Za-z0-9_-]+")
GHOSTTY_APP = "/Applications/Ghostty.app/Contents/MacOS/ghostty"
SOURCE_COMMIT = "bc761cd4582d5d22072c42bd00f9f18900d464aa"
SOURCE_URL = (
    "https://raw.githubusercontent.com/jakobhoeg/vscode-pokemon/"
    f"{SOURCE_COMMIT}/media/{{folder}}/{{name}}/default_{{kind}}_8fps.gif"
)
SOURCE_PAGE = "https://github.com/jakobhoeg/vscode-pokemon/tree/main/media"
SOURCE_FOLDERS = ("gen1", "gen2", "gen3", "gen4", "gen5")
MAX_DOWNLOAD_BYTES = 1 << 20

Color = tuple[int, int, int]
Pixel = Color | None


class ShaderError(Exception):
    pass


@dataclass(frozen=True)
class Species:
    side: int
    walk: tuple[tuple[int, ...], ...]
    idle: tuple[tuple[int, ...], ...]
    palette: tuple[Color, ...]


def build_species(name: str, walk_gif: bytes, idle_gif: bytes) -> Species:
    colors: dict[Color, int] = {}
    sides = []
    animations = []
    for kind, data in (("walk", walk_gif), ("idle", idle_gif)):
        try:
            side, frames = decode_gif(data)
        except ShaderError as error:
            raise ShaderError(f"{name}: {kind} sprite: {error}") from error
        sides.append(side)
        animations.append(tuple(
            tuple(0 if pixel is None else colors.setdefault(pixel, len(colors) + 1) for pixel in frame)
            for frame in frames
        ))
    if sides[0] != sides[1]:
        raise ShaderError(f"{name}: the walk sprite is {sides[0]} pixels wide and the idle sprite is {sides[1]}")
    if len(colors) > MAX_COLORS:
        raise ShaderError(f"{name}: {len(colors)} colors, a sprite can have {MAX_COLORS}")
    return Species(sides[0], animations[0], animations[1], tuple(colors))


def pack_frames(frames: Iterable[Sequence[int]]) -> list[int]:
    words = []
    for frame in frames:
        for start in range(0, len(frame), 8):
            word = 0
            for offset, value in enumerate(frame[start:start + 8]):
                word |= value << (4 * offset)
            words.append(word)
    return words


@dataclass(frozen=True)
class Group:
    name: str
    walk: tuple[str, ...]
    fly: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    scale: float
    opacity: float
    speed: float
    segment: float
    groups: tuple[Group, ...]


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return _parse_config(raw)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ShaderError) as error:
        raise ShaderError(f"{path}: {error}") from error


def _parse_config(raw: dict) -> Config:
    settings = dict(DEFAULT_SETTINGS)
    groups = []
    for key, value in raw.items():
        if isinstance(value, dict):
            groups.append(_parse_group(key, value))
        elif key in settings:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
                raise ShaderError(f"{key} must be a number above 0")
            settings[key] = float(value)
        else:
            raise ShaderError(f"unknown setting {key!r}")
    if settings["opacity"] > 1:
        raise ShaderError("opacity must be 1 or less")
    if not groups:
        raise ShaderError("no generation table")
    return Config(**settings, groups=tuple(groups))


def _parse_group(name: str, table: dict) -> Group:
    if not GROUP_NAME.fullmatch(name):
        raise ShaderError(f"generation name {name!r} can have letters, digits, underscores, and hyphens only")
    lists: dict[str, tuple[str, ...]] = {"walk": (), "fly": ()}
    for key, value in table.items():
        if key not in lists:
            raise ShaderError(f"[{name}]: unknown key {key!r}")
        if not isinstance(value, list):
            raise ShaderError(f"[{name}]: {key} must be a list of Pokémon names")
        for item in value:
            if not isinstance(item, str) or not POKEMON_NAME.fullmatch(item):
                raise ShaderError(
                    f"[{name}]: {key} has {item!r}, and a Pokémon name has letters, digits, and underscores only"
                )
        lists[key] = tuple(value)
    if not lists["walk"] and not lists["fly"]:
        raise ShaderError(f"[{name}]: no Pokémon")
    return Group(name, lists["walk"], lists["fly"])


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


def fetch_sprites(name: str, cache_dir: Path, download: Callable[[str], bytes | None]) -> tuple[bytes, bytes]:
    walk_path = cache_dir / f"{name}_walk.gif"
    idle_path = cache_dir / f"{name}_idle.gif"
    if walk_path.is_file() and idle_path.is_file():
        return walk_path.read_bytes(), idle_path.read_bytes()
    for folder in SOURCE_FOLDERS:
        walk = download(SOURCE_URL.format(folder=folder, name=name, kind="walk"))
        if walk is None:
            continue
        idle = download(SOURCE_URL.format(folder=folder, name=name, kind="idle"))
        if idle is None:
            raise ShaderError(f"{name}: the sprite source has a walk sprite but no idle sprite")
        cache_dir.mkdir(parents=True, exist_ok=True)
        write_atomically(walk_path, walk)
        write_atomically(idle_path, idle)
        return walk, idle
    raise ShaderError(f"{name}: not in the sprite source, see the names at {SOURCE_PAGE}")


def download(url: str) -> bytes | None:
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise ShaderError(f"cannot download {url}: HTTP {error.code}") from error
    except OSError as error:
        raise ShaderError(f"cannot download {url}: {error}") from error
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ShaderError(f"cannot download {url}: more than {MAX_DOWNLOAD_BYTES} bytes")
    return data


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
    try:
        return _decode_gif(data)
    except (IndexError, struct.error) as error:
        raise ShaderError("truncated GIF file") from error


def _decode_gif(data: bytes) -> tuple[int, list[tuple[Pixel, ...]]]:
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ShaderError("not a GIF file")
    width, height, flags = struct.unpack_from("<HHB", data, 6)
    if width != height or width % 8 or not 0 < width <= MAX_SIDE:
        raise ShaderError(f"unsupported sprite size {width}x{height}")
    position = 13
    global_table = None
    if flags & 0x80:
        size = 3 << ((flags & 7) + 1)
        global_table = data[position:position + size]
        position += size

    canvas: list[Pixel] = [None] * (width * width)
    frames = []
    transparent = None
    disposal = 0
    while True:
        block = data[position]
        position += 1
        if block == 0x3B:
            break
        if block == 0x21:
            label = data[position]
            body, position = _sub_blocks(data, position + 1)
            if label == 0xF9:
                disposal = (body[0] >> 2) & 7
                transparent = body[3] if body[0] & 1 else None
            continue
        if block != 0x2C:
            raise ShaderError("corrupt GIF file")

        left, top, frame_width, frame_height, frame_flags = struct.unpack_from("<HHHHB", data, position)
        position += 9
        if frame_flags & 0x40:
            raise ShaderError("interlaced GIF frames are not supported")
        if left + frame_width > width or top + frame_height > width:
            raise ShaderError("GIF frame outside the canvas")
        table = global_table
        if frame_flags & 0x80:
            size = 3 << ((frame_flags & 7) + 1)
            table = data[position:position + size]
            position += size
        if table is None:
            raise ShaderError("GIF frame without a color table")
        min_code_size = data[position]
        compressed, position = _sub_blocks(data, position + 1)
        indexes = _lzw_decode(min_code_size, compressed)
        if len(indexes) < frame_width * frame_height:
            raise ShaderError("truncated GIF image data")

        before = list(canvas) if disposal == 3 else None
        for row in range(frame_height):
            for column in range(frame_width):
                index = indexes[row * frame_width + column]
                if index != transparent:
                    canvas[(top + row) * width + left + column] = _color(table, index)
        frames.append(tuple(canvas))
        if disposal == 2:
            for row in range(top, top + frame_height):
                start = row * width + left
                canvas[start:start + frame_width] = [None] * frame_width
        elif before is not None:
            canvas = before
        transparent = None
        disposal = 0

    if not frames:
        raise ShaderError("GIF file without frames")
    return width, frames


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


def _lzw_decode(min_code_size: int, data: bytes) -> bytes:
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
            previous = entry
    return bytes(out)
