#!/usr/bin/env python3
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

MAX_SIDE = 96
MAX_COLORS = 15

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
