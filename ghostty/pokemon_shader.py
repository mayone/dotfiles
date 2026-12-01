#!/usr/bin/env python3
import argparse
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
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

MAX_SIDE = 96
MAX_FRAMES = 64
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
DOWNLOAD_WORKERS = 8

Color = tuple[int, int, int]
Pixel = Color | None


class ShaderError(Exception):
    pass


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
        for kind, data in (("walk", walk), ("idle", idle)):
            try:
                decode_gif(data)
            except ShaderError as error:
                raise ShaderError(f"{name}: the downloaded {kind} sprite is not a usable GIF: {error}") from error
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
        error.close()
        if error.code == 404:
            return None
        raise ShaderError(f"cannot download {url}: HTTP {error.code}") from error
    except (OSError, http.client.HTTPException) as error:
        raise ShaderError(f"cannot download {url}: {str(error) or type(error).__name__}") from error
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
        if len(frames) == MAX_FRAMES:
            raise ShaderError(f"more than {MAX_FRAMES} frames")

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
        indexes = _lzw_decode(min_code_size, compressed, frame_width * frame_height)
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


SHADER_TEMPLATE = """// Generated by ghostty/pokemon_shader.py from ghostty/pokemon.toml. Do not edit.
const int SPECIES = {species};
const int COUNT = {count};
const int WALKERS = {walkers};
const float SCALE = {scale};
const float OPACITY = {opacity};
const float SPEED = {speed};
const float SEGMENT = {segment};
const float FRAMES_PER_SECOND = 8.0;
const float FLY_SPEED = 1.5;
const float HOVER = 2.0;
const bool LINEAR = {linear};
const bool Y_DOWN = {y_down};

const int SPECIES_OF[COUNT] = int[COUNT]({species_of});

const ivec2 SHAPE[SPECIES] = ivec2[SPECIES](
{shape}
);

const ivec4 ANIM[SPECIES] = ivec4[SPECIES](
{anim}
);

const vec3 PAL[SPECIES * 16] = vec3[SPECIES * 16](
{palette}
);

const uint PIX[{words}] = uint[{words}](
{pixels}
);

uint hash(uint value) {{
    uint state = value * 747796405u + 2891336453u;
    uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
    return (word >> 22u) ^ word;
}}

float random(uint seed) {{
    return float(hash(seed) >> 8u) * (1.0 / 16777216.0);
}}

vec2 waypoint(uint sprite, uint leg, vec2 range) {{
    uint seed = sprite * 0x9E3779B9u + leg * 0x85EBCA6Bu + 0x27D4EB2Fu;
    return vec2(random(seed), random(seed ^ 0xC2B2AE35u)) * range;
}}

uint texel(ivec2 shape, int frame, int x, int y) {{
    int pixel = (frame * shape.x + y) * shape.x + x;
    return (PIX[shape.y + (pixel >> 3)] >> uint((pixel & 7) * 4)) & 15u;
}}

vec3 toLinear(vec3 color) {{
    color = max(color, vec3(0.0));
    return mix(color / 12.92, pow((color + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), color));
}}

vec3 toEncoded(vec3 color) {{
    color = max(color, vec3(0.0));
    return mix(color * 12.92, 1.055 * pow(color, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), color));
}}

void mainImage(out vec4 fragColor, in vec2 fragCoord) {{
    vec4 terminal = texture(iChannel0, fragCoord / iResolution.xy);
    fragColor = terminal;

    vec3 shown = LINEAR ? toEncoded(terminal.rgb) : terminal.rgb;
    float onBackground = 1.0 - smoothstep(0.02, 0.08, distance(shown, iBackgroundColor));
    if (onBackground <= 0.0) return;

    for (int sprite = 0; sprite < COUNT; sprite++) {{
        uint id = uint(sprite);
        bool flies = sprite >= WALKERS;
        int species = SPECIES_OF[sprite];
        ivec2 shape = SHAPE[species];
        float side = float(shape.x);
        vec2 range = max(iResolution.xy - vec2(side * SCALE), vec2(1.0));

        float segment = SEGMENT * (0.75 + 0.5 * random(id * 31u + 7u));
        float legs = iTime / segment + random(id * 17u + 3u);
        float leg = floor(legs);
        float progress = legs - leg;
        vec2 from = waypoint(id, uint(leg), range);
        vec2 to = waypoint(id, uint(leg) + 1u, range);
        float speed = SPEED * SCALE * (flies ? FLY_SPEED : 1.0);
        float moving = min(distance(from, to) / (speed * segment), 0.9);
        vec2 position = mix(from, to, clamp(progress / max(moving, 0.0001), 0.0, 1.0));
        if (flies) position.y += sin(iTime * 2.4 + float(sprite) * 1.7) * HOVER * SCALE;

        vec2 local = (fragCoord - floor(position)) / SCALE;
        if (local.x < 0.0 || local.y < 0.0 || local.x >= side || local.y >= side) continue;

        bool walks = progress < moving;
        ivec4 anim = ANIM[species];
        int first = walks ? anim.x : anim.z;
        int count = walks ? anim.y : anim.w;
        int frame = first + int(mod(floor(iTime * FRAMES_PER_SECOND), float(count)));
        int x = int(local.x);
        int y = Y_DOWN ? int(local.y) : shape.x - 1 - int(local.y);
        if (walks && to.x < from.x) x = shape.x - 1 - x;
        uint index = texel(shape, frame, x, y);
        if (index == 0u) continue;

        vec3 blended = mix(shown, PAL[species * 16 + int(index)], OPACITY * onBackground);
        fragColor.rgb = LINEAR ? toLinear(blended) : blended;
    }}
}}
"""


def render_shader(group: Group, species: Mapping[str, Species], config: Config, platform: Platform) -> str:
    sprites = group.walk + group.fly
    names = list(dict.fromkeys(sprites))
    shapes = []
    animations = []
    palette = []
    words: list[int] = []
    for name in names:
        entry = species[name]
        shapes.append(f"    ivec2({entry.side}, {len(words)})")
        animations.append(f"    ivec4(0, {len(entry.walk)}, {len(entry.walk)}, {len(entry.idle)})")
        unused = [(0, 0, 0)] * (MAX_COLORS - len(entry.palette))
        for color in ((0, 0, 0), *entry.palette, *unused):
            palette.append("    vec3({:.4f}, {:.4f}, {:.4f})".format(*(part / 255 for part in color)))
        words.extend(pack_frames(entry.walk + entry.idle))
    rows = [", ".join(f"0x{word:08X}u" for word in words[start:start + 8]) for start in range(0, len(words), 8)]
    return SHADER_TEMPLATE.format(
        species=len(names),
        count=len(sprites),
        walkers=len(group.walk),
        scale=repr(config.scale),
        opacity=repr(config.opacity),
        speed=repr(config.speed),
        segment=repr(config.segment),
        linear=str(platform.linear).lower(),
        y_down=str(platform.y_down).lower(),
        species_of=", ".join(str(names.index(name)) for name in sprites),
        shape=",\n".join(shapes),
        anim=",\n".join(animations),
        palette=",\n".join(palette),
        words=len(words),
        pixels=",\n".join(f"    {row}" for row in rows),
    )


def write_shaders(shaders: Mapping[str, str], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {f"pokemon-{name}.glsl": shader for name, shader in shaders.items()}
    for file_name, shader in files.items():
        write_atomically(out_dir / file_name, shader.encode())
    for path in out_dir.glob("pokemon-*.glsl"):
        if path.name not in files:
            path.unlink()
    link = out_dir / "pokemon.glsl"
    if not link.exists():
        link.unlink(missing_ok=True)
        link.symlink_to(next(iter(files)))


def default_cache_dir() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache_home) / "dotfiles" / "pokemon-sprites" / SOURCE_COMMIT


def main(
    argv: Sequence[str] | None = None,
    *,
    download: Callable[[str], bytes | None] = download,
    shown_config: Callable[[], str | None] = read_ghostty_config,
) -> int:
    parser = argparse.ArgumentParser(description="Generate the Pokémon background shaders of Ghostty.")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("pokemon.toml"))
    parser.add_argument("--out-dir", type=Path, default=Path.home() / ".config" / "ghostty" / "shaders")
    parser.add_argument("--cache-dir", type=Path, default=default_cache_dir())
    arguments = parser.parse_args(argv)
    try:
        config = load_config(arguments.config)
        platform = detect_platform(sys.platform, shown_config())
        names = list(dict.fromkeys(name for group in config.groups for name in group.walk + group.fly))
        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
            sprites = list(pool.map(lambda name: fetch_sprites(name, arguments.cache_dir, download), names))
        species = {name: build_species(name, *gifs) for name, gifs in zip(names, sprites)}
        shaders = {group.name: render_shader(group, species, config, platform) for group in config.groups}
        write_shaders(shaders, arguments.out_dir)
    except (ShaderError, OSError) as error:
        print(f"pokemon_shader: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(shaders)} Pokémon shaders to {arguments.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
