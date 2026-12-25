import base64
import contextlib
import dataclasses
import http.server
import io
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import tracemalloc
import unittest
import zlib
from pathlib import Path
from unittest import mock

import sprite_shader
from sprite_shader import ShaderError

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
WHITE = (255, 255, 255)

COMMIT = "bc761cd4582d5d22072c42bd00f9f18900d464aa"
SOURCE = f"https://raw.githubusercontent.com/jakobhoeg/vscode-pokemon/{COMMIT}/media"
POKEMON_SOURCE = sprite_shader.Source(
    commit=COMMIT,
    urls=tuple(
        f"{SOURCE}/{folder}/{{name}}/default_{{kind}}_8fps.gif" for folder in ("gen1", "gen2", "gen3", "gen4", "gen5")
    ),
    page=f"https://github.com/jakobhoeg/vscode-pokemon/tree/{COMMIT}/media",
    download=sprite_shader.download,
)
ITEM_COMMIT = "97d1af6e69e0ca7b988526c1722d4e7f63ab5790"
ITEMS = f"https://raw.githubusercontent.com/PokeAPI/sprites/{ITEM_COMMIT}/sprites/items"
BALL_SOURCE = sprite_shader.Source(
    commit=ITEM_COMMIT,
    urls=(f"{ITEMS}/{{name}}.png",),
    page=f"https://api.github.com/repos/PokeAPI/sprites/git/trees/{ITEM_COMMIT}:sprites/items",
    download=sprite_shader.download,
)
THEME = sprite_shader.Theme("pokemon", "Pokémon", "Pokémon", "Pokémon", "generation", POKEMON_SOURCE, BALL_SOURCE)
OTHER = sprite_shader.Theme("miffy", "Miffy", "character", "characters", "group", POKEMON_SOURCE)
GITHUB = sprite_shader.Theme("miffy", "Miffy", "character", "characters", "group", None)
SHA = "a" * 40


def lzw_encode(min_code_size, indexes, reset_every=None):
    clear = 1 << min_code_size
    table = {bytes([value]): value for value in range(clear)}
    next_code = clear + 2
    code_size = min_code_size + 1
    out = bytearray()
    bits = 0
    bit_count = 0

    def emit(code):
        nonlocal bits, bit_count
        bits |= code << bit_count
        bit_count += code_size
        while bit_count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            bit_count -= 8

    emit(clear)
    current = b""
    for position, index in enumerate(indexes):
        if reset_every and position and position % reset_every == 0:
            emit(table[current])
            emit(clear)
            table = {bytes([value]): value for value in range(clear)}
            next_code = clear + 2
            code_size = min_code_size + 1
            current = b""
        candidate = current + bytes([index])
        if candidate in table:
            current = candidate
            continue
        emit(table[current])
        if next_code < 4096:
            table[candidate] = next_code
            next_code += 1
            if next_code > (1 << code_size) and code_size < 12:
                code_size += 1
        current = bytes([index])
    if current:
        emit(table[current])
    emit(clear + 1)
    if bit_count:
        out.append(bits & 0xFF)
    return bytes(out)


def lzw_growing_run(min_code_size):
    clear = 1 << min_code_size
    codes = [(clear, min_code_size + 1), (0, min_code_size + 1)]
    table_length = clear + 2
    code_size = min_code_size + 1
    while table_length < 4096:
        codes.append((table_length, code_size))
        table_length += 1
        if table_length == 1 << code_size and code_size < 12:
            code_size += 1
    out = bytearray()
    bits = 0
    bit_count = 0
    for code, size in codes:
        bits |= code << bit_count
        bit_count += size
        while bit_count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            bit_count -= 8
    out.append(bits & 0xFF)
    return bytes(out)


def sub_blocks(data):
    out = bytearray()
    for start in range(0, len(data), 255):
        chunk = data[start:start + 255]
        out += bytes([len(chunk)]) + chunk
    return bytes(out) + b"\x00"


def color_table(palette):
    bits = max(1, (len(palette) - 1).bit_length())
    table = b"".join(bytes(color) for color in palette)
    return bits, table + bytes(3 * ((1 << bits) - len(palette)))


def make_gif(side, frames, palette, *, height=None, version=b"GIF89a"):
    bits, table = color_table(palette) if palette else (1, b"")
    out = bytearray(version)
    out += struct.pack("<HHBBB", side, side if height is None else height, (0x80 | (bits - 1)) if palette else 0, 0, 0)
    out += table
    for frame in frames:
        transparent = frame.get("transparent")
        packed = (frame.get("disposal", 0) << 2) | (transparent is not None)
        if version == b"GIF89a":
            out += b"\x21\xF9\x04" + struct.pack("<BHB", packed, 12, transparent or 0) + b"\x00"
        flags = 0x40 if frame.get("interlaced") else 0
        local_table = b""
        code_bits = bits
        if "palette" in frame:
            code_bits, local_table = color_table(frame["palette"])
            flags |= 0x80 | (code_bits - 1)
        out += b"\x2C" + struct.pack(
            "<HHHHB",
            frame.get("left", 0),
            frame.get("top", 0),
            frame.get("width", side),
            frame.get("height", side),
            flags,
        )
        out += local_table
        min_code_size = max(2, code_bits)
        data = frame.get("data") or lzw_encode(min_code_size, frame["pixels"], frame.get("reset_every"))
        out += bytes([min_code_size]) + sub_blocks(data)
    out += b"\x3B"
    return bytes(out)


def filled(side, index):
    return [index] * (side * side)


def varied(side, colors):
    state = 12345
    pixels = []
    for _ in range(side * side):
        state = (state * 1103515245 + 12345) % (1 << 31)
        pixels.append((state >> 16) % colors)
    return pixels


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNGS_WRITTEN_BY_FFMPEG = {
    "sub": (
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAACXBIWXMAAAAAAAAAAQCEeRdzAAABE0lEQVR4nAEIAff+AdwEZf9D"
        "qbgAuziPAER6ZwBbDeoAhq2yAB7r/QAA/n8AAXhzOv9n7HQAKfojADG3+gBcpQEAlFwzAI1RLwCGlwcAAUuUKP++6BwA+eJSALGM"
        "1wAhQxQAlYJfAB6dvABghpoAASxgyf/IGS0ArHKdAER3fwApaaEACJ+3AFNQJAAMTrgAAfPOs/8FAioAwyiCAGn6cwD0lSkAbzO5"
        "AKvr5wALa+EAAXjWf//1IpIAvIaCAKKUMgADSCwASL7mAKbshADdYZYAAZRxxP8Y+eUAGAseAG7DOwDTAyoAFcG/AMTTfQACrVQA"
        "AR6XG//tBqMAWDbUAEwMEADoRKMAVLrCAIUiUQD60J8AK21kZkgHMGkAAAAASUVORK5CYII="
    ),
    "up": (
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAACXBIWXMAAAAAAAAAAQCEeRdzAAABE0lEQVR4nAEIAff+AdwEZf9D"
        "qbgAuziPAER6ZwBbDeoAhq2yAB7r/QAA/n8AApxv1QDAspEALnQlABuxuAAcSc8AKvhQAJleggAf9woAAtMh7gAqHZYA+gXFAHra"
        "ogA/eLUAQJ7hANHqbgCr2QEAAuHMoQDr/bIAno39ADF4pQA5njIArLuKAOFu8gCNNhAAAsdu6gAEV+cAGw3MAECQwAALvEgAclBK"
        "AMrrDQDJCDYAAoUIzAB1KDQAboY0AKcg8wC20/YAj14jAIpfwABcVXUAAhybRQA/cpgAm/c0AGcmPQA34TsABOQUACLLDQBHF8sA"
        "AoomVwBfMxUAn17LAH2noACS6BkA0eEcAJIw8ACKUzsApEFfY33Q64cAAAAASUVORK5CYII="
    ),
    "average": (
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAACXBIWXMAAAAAAAAAAQCEeRdzAAABE0lEQVR4nAEIAff+AdwEZf9D"
        "qbgAuziPAER6ZwBbDeoAhq2yAB7r/QAA/n8AAwpxCICUz4MALLckACa0WQA8d+gAX6pCAJNYWQDTxwkAAw9bC4B0A9kA+vQMAJaz"
        "vQAwXuUA65AgAPjEFQCGMM4AAwcWtYDaC3AAJYDNADt4kgAxhGoA2q2hABpfCwDNQuQAA92eT4AFLQkA7xunAFVFmgAAqTkAcUIC"
        "ALvr+gDqugwAA/9vJoC1JWMAlYZbAKVaEwBdDhEAbI4FAJimogAdW4YAA1gGhYAstj8AWgEpAGv1PACF8rMADdNqAHNPxQAl4hAA"
        "A9RfuYCmHVwA/ErQAGVaWAA9lt4Ak05vAIwpIQDCEm0A40VcHbKvNy0AAAAASUVORK5CYII="
    ),
    "paeth": (
        "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAACXBIWXMAAAAAAAAAAQCEeRdzAAABE0lEQVR4nAEIAff+AdwEZf9D"
        "qbgAuziPAER6ZwBbDeoAhq2yAB7r/QAA/n8ABJxv1QDAspEAKawjADG3uAAcpc8AKqVQAJleLwCGlwoABNMh7gAqCZYA+uJSAHra"
        "1wAhQxQA1J4UANGdbgCr2ZoABOHMoQDrGS0ArI2dADF3pQApnqEACJ+KAFNuJACNNhAABMdu6gAEAucAGw3MAECQwAALlSkAb1AB"
        "AKvr5wALCDYABIUIzAD1Il4AvIaCAKeU8wADSPYASJEjAKbspwDdYZYABBybRQAY+SoAVwseAGcmOwDT4SoAFeS/ACLTDQAkrcsA"
        "BIomVwDtBqMAWDbLAH1qoADoRKMAVOEcAIUwUQD6ADsAnBFcQUaBKccAAAAASUVORK5CYII="
    ),
}


def png_chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png_filter(filter_type, line, previous, step):
    out = bytearray()
    for position, value in enumerate(line):
        left = line[position - step] if position >= step else 0
        up = previous[position]
        upper_left = previous[position - step] if position >= step else 0
        if filter_type == 1:
            predicted = left
        elif filter_type == 2:
            predicted = up
        elif filter_type == 3:
            predicted = (left + up) // 2
        elif filter_type == 4:
            estimate = left + up - upper_left
            predicted = min((left, up, upper_left), key=lambda candidate: abs(estimate - candidate))
        else:
            predicted = 0
        out.append((value - predicted) & 0xFF)
    return bytes(out)


def make_png(
    width, height, rows, *, color_type=3, depth=8, palette=(), alpha=None, filters=None, interlace=0, idat_parts=1
):
    lines = []
    for row in rows:
        if color_type == 3:
            bits = "".join(format(index, f"0{depth}b") for index in row)
            bits += "0" * (-len(bits) % 8)
            lines.append(bytes(int(bits[start:start + 8], 2) for start in range(0, len(bits), 8)))
        else:
            lines.append(b"".join(value.to_bytes(depth // 8, "big") for sample in row for value in sample))
    step = 1 if color_type == 3 else len(rows[0][0]) * depth // 8
    raw = bytearray()
    previous = bytes(len(lines[0])) if lines else b""
    for filter_type, line in zip(filters or [0] * len(lines), lines):
        raw += bytes([filter_type]) + png_filter(filter_type, line, previous, step)
        previous = line
    compressed = zlib.compress(bytes(raw))
    part = -(-len(compressed) // idat_parts)
    out = PNG_SIGNATURE + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, interlace))
    if palette:
        out += png_chunk(b"PLTE", b"".join(bytes(color) for color in palette))
    if alpha is not None:
        out += png_chunk(b"tRNS", bytes(alpha))
    for start in range(0, len(compressed), part):
        out += png_chunk(b"IDAT", compressed[start:start + part])
    return out + png_chunk(b"IEND", b"")


class DecodeGifTest(unittest.TestCase):
    # Equivalence Class: one full-canvas frame without transparency — every pixel is its palette color
    def test_single_frame_maps_each_index_to_its_palette_color(self):
        pixels = filled(8, 0)
        pixels[0] = 1
        pixels[63] = 2

        side, frames = sprite_shader.decode_gif(make_gif(8, [{"pixels": pixels}], [RED, GREEN, BLUE]))

        self.assertEqual(side, 8)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0], GREEN)
        self.assertEqual(frames[0][1], RED)
        self.assertEqual(frames[0][63], BLUE)

    # Equivalence Class: a frame with a transparent index on an empty canvas — those pixels are None
    def test_transparent_index_leaves_the_pixel_empty(self):
        pixels = filled(8, 0)
        pixels[9] = 1

        _, frames = sprite_shader.decode_gif(
            make_gif(8, [{"pixels": pixels, "transparent": 0}], [RED, GREEN])
        )

        self.assertIsNone(frames[0][0])
        self.assertEqual(frames[0][9], GREEN)

    # Equivalence Class: a sub-rectangle frame after a frame that stays — it draws over the earlier canvas
    def test_sub_rectangle_frame_draws_over_the_previous_frame(self):
        gif = make_gif(
            8,
            [
                {"pixels": filled(8, 0), "disposal": 1},
                {"pixels": [2] * 4, "left": 3, "top": 4, "width": 2, "height": 2},
            ],
            [RED, GREEN, BLUE],
        )

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1][0], RED)
        self.assertEqual(frames[1][4 * 8 + 3], BLUE)
        self.assertEqual(frames[1][5 * 8 + 4], BLUE)
        self.assertEqual(frames[1][6 * 8 + 3], RED)
        self.assertEqual(frames[0][4 * 8 + 3], RED)

    # Equivalence Class: a transparent pixel in a later frame — the earlier pixel shows through
    def test_transparent_pixel_keeps_the_previous_frame(self):
        second = filled(8, 0)
        second[5] = 2
        gif = make_gif(
            8,
            [{"pixels": filled(8, 1), "disposal": 1}, {"pixels": second, "transparent": 0}],
            [RED, GREEN, BLUE],
        )

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(frames[1][0], GREEN)
        self.assertEqual(frames[1][5], BLUE)

    # Equivalence Class: a frame disposed to the background — its rectangle is empty in the next frame
    def test_disposal_to_background_clears_the_frame_rectangle(self):
        gif = make_gif(
            8,
            [
                {"pixels": filled(8, 0), "disposal": 1},
                {"pixels": [1] * 16, "width": 4, "height": 4, "disposal": 2},
                {"pixels": [2] * 4, "left": 6, "top": 6, "width": 2, "height": 2},
            ],
            [RED, GREEN, BLUE],
        )

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(frames[1][0], GREEN)
        self.assertIsNone(frames[2][0])
        self.assertIsNone(frames[2][3 * 8 + 3])
        self.assertEqual(frames[2][4], RED)
        self.assertEqual(frames[2][4 * 8], RED)
        self.assertEqual(frames[2][6 * 8 + 6], BLUE)

    # Equivalence Class: a frame disposed to the previous canvas — the canvas before it comes back
    def test_disposal_to_previous_restores_the_earlier_canvas(self):
        gif = make_gif(
            8,
            [
                {"pixels": filled(8, 0), "disposal": 1},
                {"pixels": [1] * 16, "width": 4, "height": 4, "disposal": 3},
                {"pixels": [2] * 4, "left": 6, "top": 6, "width": 2, "height": 2},
            ],
            [RED, GREEN, BLUE],
        )

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(frames[1][0], GREEN)
        self.assertEqual(frames[2][0], RED)
        self.assertEqual(frames[2][6 * 8 + 6], BLUE)

    # Equivalence Class: a frame with a local color table — the local colors replace the global ones
    def test_local_color_table_overrides_the_global_one(self):
        gif = make_gif(8, [{"pixels": filled(8, 1), "palette": [BLUE, WHITE]}], [RED, GREEN])

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(frames[0][0], WHITE)

    # Equivalence Class: image data whose codes grow past the first code size — every pixel still decodes
    def test_varied_pixels_decode_after_the_code_size_grows(self):
        palette = [(value * 16, 255 - value * 16, value) for value in range(16)]
        pixels = varied(64, 16)

        side, frames = sprite_shader.decode_gif(make_gif(64, [{"pixels": pixels}], palette))

        self.assertEqual(side, 64)
        self.assertEqual(frames[0], tuple(palette[index] for index in pixels))

    # Equivalence Class: image data with more strings than the code table holds — later pixels still decode
    def test_varied_pixels_decode_after_the_code_table_is_full(self):
        palette = [(value, value * 2, 255 - value) for value in range(64)]
        pixels = varied(96, 64)

        _, frames = sprite_shader.decode_gif(make_gif(96, [{"pixels": pixels}], palette))

        self.assertEqual(frames[0], tuple(palette[index] for index in pixels))

    # Equivalence Class: image data that clears its code table in the middle — the pixels after the clear decode
    def test_pixels_decode_after_a_clear_code(self):
        palette = [(value * 16, 255 - value * 16, value) for value in range(16)]
        pixels = varied(64, 16)

        _, frames = sprite_shader.decode_gif(make_gif(64, [{"pixels": pixels, "reset_every": 100}], palette))

        self.assertEqual(frames[0], tuple(palette[index] for index in pixels))

    # Equivalence Class: image data that expands to megabytes for a frame of 64 pixels — decoding stops at the frame
    def test_image_data_beyond_the_frame_is_not_decoded(self):
        gif = make_gif(8, [{"data": lzw_growing_run(2)}], [RED, GREEN])

        tracemalloc.start()
        try:
            _, frames = sprite_shader.decode_gif(gif)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertEqual(frames[0], (RED,) * 64)
        self.assertLess(peak, 1 << 20)

    # Equivalence Class: 64 frames — decodes
    def test_frame_count_at_the_limit_decodes(self):
        _, frames = sprite_shader.decode_gif(make_gif(8, [{"pixels": filled(8, 1)}] * 64, [RED, GREEN]))

        self.assertEqual(len(frames), 64)

    # Equivalence Class: 65 frames — ShaderError
    def test_frame_count_above_the_limit_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "frames"):
            sprite_shader.decode_gif(make_gif(8, [{"pixels": filled(8, 1)}] * 65, [RED, GREEN]))

    # Equivalence Class: a GIF87a file whose only color table belongs to the frame — decodes
    def test_gif87a_with_only_a_local_color_table_decodes(self):
        gif = make_gif(8, [{"pixels": filled(8, 1), "palette": [BLUE, WHITE]}], None, version=b"GIF87a")

        _, frames = sprite_shader.decode_gif(gif)

        self.assertEqual(frames[0], (WHITE,) * 64)

    # Equivalence Class: a frame without any color table — ShaderError
    def test_frame_without_a_color_table_is_rejected(self):
        with self.assertRaises(ShaderError):
            sprite_shader.decode_gif(make_gif(8, [{"pixels": filled(8, 1)}], None, version=b"GIF87a"))

    # Equivalence Class: one index repeated across the frame — codes that refer to themselves decode
    def test_repeated_pixels_decode(self):
        _, frames = sprite_shader.decode_gif(make_gif(8, [{"pixels": filled(8, 1)}], [RED, GREEN]))

        self.assertEqual(frames[0], (GREEN,) * 64)

    # Equivalence Class: bytes that are not a GIF — ShaderError
    def test_other_file_formats_are_rejected(self):
        with self.assertRaises(ShaderError):
            sprite_shader.decode_gif(b"\x89PNG\r\n\x1a\n" + bytes(64))

    # Equivalence Class: a canvas that is not square — ShaderError that names the size
    def test_non_square_canvas_is_rejected(self):
        gif = make_gif(8, [{"pixels": [0] * 128, "height": 16}], [RED, GREEN], height=16)

        with self.assertRaisesRegex(ShaderError, "8x16"):
            sprite_shader.decode_gif(gif)

    # Equivalence Class: a side that is not a multiple of 8 — ShaderError that names the size
    def test_side_that_does_not_fill_whole_words_is_rejected(self):
        gif = make_gif(12, [{"pixels": filled(12, 0)}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "12x12"):
            sprite_shader.decode_gif(gif)

    # Equivalence Class: a side above 96 pixels — ShaderError that names the size
    def test_side_above_the_limit_is_rejected(self):
        gif = make_gif(104, [{"pixels": filled(104, 0)}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "104x104"):
            sprite_shader.decode_gif(gif)

    # Equivalence Class: a side of exactly 96 pixels — decodes
    def test_side_at_the_limit_decodes(self):
        side, frames = sprite_shader.decode_gif(make_gif(96, [{"pixels": filled(96, 1)}], [RED, GREEN]))

        self.assertEqual(side, 96)
        self.assertEqual(frames[0][96 * 96 - 1], GREEN)

    # Equivalence Class: an interlaced frame — ShaderError
    def test_interlaced_frame_is_rejected(self):
        gif = make_gif(8, [{"pixels": filled(8, 0), "interlaced": True}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "interlaced"):
            sprite_shader.decode_gif(gif)

    # Equivalence Class: a file cut off in the middle — ShaderError
    def test_truncated_file_is_rejected(self):
        gif = make_gif(8, [{"pixels": filled(8, 1)}], [RED, GREEN])

        for length in (5, 12, 20, len(gif) - 6):
            with self.subTest(length=length), self.assertRaises(ShaderError):
                sprite_shader.decode_gif(gif[:length])

    # Equivalence Class: a GIF without any frame — ShaderError
    def test_file_without_frames_is_rejected(self):
        with self.assertRaises(ShaderError):
            sprite_shader.decode_gif(make_gif(8, [], [RED, GREEN]))

    # Equivalence Class: a frame that reaches outside the canvas — ShaderError
    def test_frame_outside_the_canvas_is_rejected(self):
        gif = make_gif(8, [{"pixels": [1] * 16, "left": 6, "top": 6, "width": 4, "height": 4}], [RED, GREEN])

        with self.assertRaises(ShaderError):
            sprite_shader.decode_gif(gif)

    # Equivalence Class: a pixel index beyond the color table — ShaderError
    def test_index_beyond_the_color_table_is_rejected(self):
        gif = bytearray(make_gif(8, [{"pixels": filled(8, 3)}], [RED, GREEN, BLUE, WHITE]))
        gif[10] = 0x80
        del gif[13 + 6:13 + 12]

        with self.assertRaises(ShaderError):
            sprite_shader.decode_gif(bytes(gif))


def sprite_gif(side, colored, palette):
    pixels = filled(side, 0)
    for position, index in colored.items():
        pixels[position] = index
    return make_gif(side, [{"pixels": pixels, "transparent": 0}], [WHITE, *palette])


def strip_gif(side, cells, frames, palette):
    """A walk sprite with `cells` directions: each frame maps (cell, position in the cell) to a palette index.

    Each frame clears the canvas after it shows, as the frames of the sprite repositories do.
    """
    width = side * cells
    images = []
    for colored in frames:
        pixels = [0] * (width * side)
        for (cell, position), index in colored.items():
            row, column = divmod(position, side)
            pixels[row * width + cell * side + column] = index
        images.append({"pixels": pixels, "height": side, "transparent": 0, "disposal": 2})
    return make_gif(width, images, [WHITE, *palette], height=side)


class DecodeStripTest(unittest.TestCase):
    # Equivalence Class: frames that hold three cells side by side — the side of a cell, three cells, and all frames of the first cell, then of the next
    def test_cells_side_by_side_come_out_cell_after_cell(self):
        gif = strip_gif(8, 3, [{(0, 0): 1, (1, 1): 1, (2, 2): 1}, {(0, 8): 2, (1, 9): 2, (2, 10): 2}], [RED, GREEN])

        side, cells, frames = sprite_shader.decode_strip(gif)

        self.assertEqual((side, cells), (8, 3))
        self.assertEqual([len(frame) for frame in frames], [64] * 6)
        self.assertEqual(
            [(frame.index(RED), RED) if RED in frame else (frame.index(GREEN), GREEN) for frame in frames],
            [(0, RED), (8, GREEN), (1, RED), (9, GREEN), (2, RED), (10, GREEN)],
        )

    # Equivalence Class: a square GIF — one cell, with the frames that decode_gif gives
    def test_square_gif_is_one_cell(self):
        gif = sprite_gif(8, {0: 1}, [RED])

        self.assertEqual(sprite_shader.decode_strip(gif), (8, 1, sprite_shader.decode_gif(gif)[1]))

    # Equivalence Class: a width that is no whole number of cells — ShaderError that names the size
    def test_width_that_is_no_whole_number_of_cells_is_rejected(self):
        gif = make_gif(20, [{"pixels": [0] * 160, "height": 8}], [RED, GREEN], height=8)

        with self.assertRaisesRegex(ShaderError, "20x8"):
            sprite_shader.decode_strip(gif)

    # Equivalence Class: a canvas that is higher than it is wide — ShaderError that names the size
    def test_canvas_higher_than_wide_is_rejected(self):
        gif = make_gif(8, [{"pixels": [0] * 128, "height": 16}], [RED, GREEN], height=16)

        with self.assertRaisesRegex(ShaderError, "8x16"):
            sprite_shader.decode_strip(gif)

    # Equivalence Class: a cell side that is not a multiple of 8 — ShaderError that names the size
    def test_cell_that_does_not_fill_whole_words_is_rejected(self):
        gif = make_gif(24, [{"pixels": [0] * 288, "height": 12}], [RED, GREEN], height=12)

        with self.assertRaisesRegex(ShaderError, "24x12"):
            sprite_shader.decode_strip(gif)

    # Equivalence Class: 16 cells — decode; 17 cells — ShaderError that names the size
    def test_sixteen_cells_are_the_most(self):
        _, cells, _ = sprite_shader.decode_strip(strip_gif(8, 16, [{(15, 0): 1}], [RED]))

        self.assertEqual(cells, 16)
        with self.assertRaisesRegex(ShaderError, "136x8"):
            sprite_shader.decode_strip(strip_gif(8, 17, [{(16, 0): 1}], [RED]))

    # Equivalence Class: the frames of all cells together — 64 decode, and 72 are a ShaderError that names the limit
    def test_frames_of_all_cells_count_toward_the_limit(self):
        _, _, frames = sprite_shader.decode_strip(strip_gif(8, 8, [{(0, 0): 1}] * 8, [RED]))

        self.assertEqual(len(frames), 64)
        with self.assertRaisesRegex(ShaderError, "64 frames"):
            sprite_shader.decode_strip(strip_gif(8, 9, [{(0, 0): 1}] * 8, [RED]))

    # Equivalence Class: a strip of cells where a plain sprite is needed — ShaderError that names the size
    def test_strip_is_no_plain_sprite(self):
        with self.assertRaisesRegex(ShaderError, "24x8"):
            sprite_shader.decode_gif(strip_gif(8, 3, [{(0, 0): 1}], [RED]))


class BuildSpeciesTest(unittest.TestCase):
    # Equivalence Class: a walk strip of three directions and a square idle sprite — three directions, and the walk frames of each direction in turn
    def test_walk_strip_gives_a_walk_for_each_direction(self):
        walk = strip_gif(8, 3, [{(0, 0): 1, (1, 1): 1, (2, 2): 1}, {(0, 3): 1, (1, 4): 1, (2, 5): 1}], [RED])
        idle = sprite_gif(8, {7: 1}, [RED])

        species = sprite_shader.build_species("miffy", walk, idle)

        self.assertEqual((species.side, species.directions), (8, 3))
        self.assertEqual([frame.index(1) for frame in species.walk], [0, 3, 1, 4, 2, 5])
        self.assertEqual(species.idle, ((0,) * 7 + (1,) + (0,) * 56,))

    # Equivalence Class: a square walk sprite — one direction
    def test_square_walk_has_one_direction(self):
        walk = sprite_gif(8, {0: 1}, [RED])

        self.assertEqual(sprite_shader.build_species("pikachu", walk, walk).directions, 1)

    # Equivalence Class: an idle sprite that is a strip — ShaderError that names the sprite, the idle animation and the size
    def test_idle_strip_is_rejected(self):
        walk = sprite_gif(8, {0: 1}, [RED])
        idle = strip_gif(8, 3, [{(0, 0): 1}], [RED])

        with self.assertRaisesRegex(ShaderError, "miffy: idle sprite.*24x8"):
            sprite_shader.build_species("miffy", walk, idle)

    # Equivalence Class: a walk strip whose cells have another side than the idle sprite — ShaderError that names the sprite and both sides
    def test_cells_of_another_side_than_the_idle_sprite_are_rejected(self):
        walk = strip_gif(8, 3, [{(0, 0): 1}], [RED])
        idle = sprite_gif(16, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "miffy: a cell of the walk sprite is 8 pixels wide and the idle sprite is 16"):
            sprite_shader.build_species("miffy", walk, idle)

    # Equivalence Class: walk and idle frames with overlapping colors — one palette, one index for each color
    def test_walk_and_idle_share_one_palette(self):
        walk = sprite_gif(8, {0: 1, 1: 2}, [RED, GREEN])
        idle = sprite_gif(8, {0: 1, 2: 2}, [GREEN, BLUE])

        species = sprite_shader.build_species("pikachu", walk, idle)

        self.assertEqual(species.side, 8)
        self.assertEqual(species.palette, (RED, GREEN, BLUE))
        self.assertEqual(species.walk, ((1, 2) + (0,) * 62,))
        self.assertEqual(species.idle, ((2, 0, 3) + (0,) * 61,))

    # Equivalence Class: a sprite with exactly 15 colors — accepted
    def test_fifteen_colors_fit(self):
        palette = [(value, 0, 0) for value in range(1, 16)]
        walk = sprite_gif(8, {position: position + 1 for position in range(15)}, palette)

        species = sprite_shader.build_species("pikachu", walk, walk)

        self.assertEqual(len(species.palette), 15)

    # Equivalence Class: a sprite with 16 colors across walk and idle — ShaderError that names the sprite
    def test_sixteen_colors_are_rejected(self):
        walk = sprite_gif(8, {position: position + 1 for position in range(15)}, [(value, 0, 0) for value in range(1, 16)])
        idle = sprite_gif(8, {0: 1}, [BLUE])

        with self.assertRaisesRegex(ShaderError, "pikachu.*16 colors"):
            sprite_shader.build_species("pikachu", walk, idle)

    # Equivalence Class: walk and idle canvases of different sizes — ShaderError that names the sprite
    def test_walk_and_idle_of_different_sizes_are_rejected(self):
        walk = sprite_gif(8, {0: 1}, [RED])
        idle = sprite_gif(16, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "pikachu"):
            sprite_shader.build_species("pikachu", walk, idle)

    # Equivalence Class: a sprite without pictures that have shadows — no second palette
    def test_sprite_without_shadows_has_one_palette(self):
        walk = sprite_gif(8, {0: 1}, [RED])

        self.assertIsNone(sprite_shader.build_species("pikachu", walk, walk).shaded)

    # Equivalence Class: a sprite and its pictures with shadows — one index for each pair of a flat color and a color with shadows, and no flat color where only the shadow is
    def test_shadows_pair_with_the_flat_colors(self):
        walk = sprite_gif(8, {0: 1, 1: 1, 3: 1}, [RED])
        idle = sprite_gif(8, {0: 1, 4: 1}, [RED])
        shaded_walk = sprite_gif(8, {0: 1, 1: 2, 2: 3, 3: 1}, [RED, GREEN, BLUE])
        shaded_idle = sprite_gif(8, {0: 2, 4: 1, 5: 3}, [RED, GREEN, BLUE])

        species = sprite_shader.build_species("miffy", walk, idle, shaded_walk, shaded_idle)

        self.assertEqual(species.palette, (RED, RED, None))
        self.assertEqual(species.shaded, (RED, GREEN, BLUE))
        self.assertEqual(species.walk, ((1, 2, 3, 1) + (0,) * 60,))
        self.assertEqual(species.idle, ((2, 0, 0, 0, 1, 3) + (0,) * 58,))

    # Equivalence Class: a walk strip and its strip with shadows — the frames of each direction pair with the frames of that direction
    def test_shadows_of_a_walk_strip_pair_direction_by_direction(self):
        walk = strip_gif(8, 2, [{(0, 0): 1, (1, 1): 1}], [RED])
        shaded_walk = strip_gif(8, 2, [{(0, 0): 1, (1, 1): 2, (1, 9): 3}], [RED, GREEN, BLUE])
        idle = sprite_gif(8, {7: 1}, [RED])

        species = sprite_shader.build_species("miffy", walk, idle, shaded_walk, idle)

        self.assertEqual(species.directions, 2)
        self.assertEqual(species.walk, ((1,) + (0,) * 63, (0, 2) + (0,) * 7 + (3,) + (0,) * 54))
        self.assertEqual((species.palette, species.shaded), ((RED, RED, None), (RED, GREEN, BLUE)))

    # Equivalence Class: pictures with shadows for one of the two animations — the other animation pairs with itself, and the sprite has its second palette
    def test_shadows_for_one_animation_pair_the_other_with_itself(self):
        walk = sprite_gif(8, {0: 1}, [RED])
        idle = sprite_gif(8, {1: 1}, [RED])
        shaded_walk = sprite_gif(8, {0: 2}, [RED, GREEN])
        shaded_idle = sprite_gif(8, {1: 2}, [RED, GREEN])

        walks = sprite_shader.build_species("miffy", walk, idle, shaded_walk)
        rests = sprite_shader.build_species("miffy", walk, idle, None, shaded_idle)

        self.assertEqual((walks.palette, walks.shaded), ((RED, RED), (GREEN, RED)))
        self.assertEqual((walks.walk, walks.idle), (((1,) + (0,) * 63,), ((0, 2) + (0,) * 62,)))
        self.assertEqual((rests.palette, rests.shaded), ((RED, RED), (RED, GREEN)))
        self.assertEqual((rests.walk, rests.idle), (((1,) + (0,) * 63,), ((0, 2) + (0,) * 62,)))

    # Equivalence Class: a flat pixel where the picture with shadows has nothing — an index with no color with shadows
    def test_flat_pixel_without_a_pixel_with_shadows_has_no_second_color(self):
        walk = sprite_gif(8, {0: 1, 1: 1}, [RED])
        shaded = sprite_gif(8, {0: 1}, [RED])

        species = sprite_shader.build_species("miffy", walk, walk, shaded, shaded)

        self.assertEqual((species.palette, species.shaded), ((RED, RED), (RED, None)))

    # Equivalence Class: pictures with shadows of another side, another count of directions or another count of frames, also where the cells of all frames together are as many — ShaderError that names the sprite and the animation
    def test_shadows_of_another_shape_are_rejected(self):
        walk = strip_gif(8, 2, [{(0, 0): 1}, {(1, 1): 1}], [RED])
        idle = sprite_gif(8, {7: 1}, [RED])
        for label, shaded_walk, shaded_idle, animation in (
            ("a larger side", walk, sprite_gif(16, {7: 1}, [RED]), "idle"),
            ("a direction more", strip_gif(8, 3, [{(0, 0): 1}, {(1, 1): 1}], [RED]), idle, "walk"),
            ("a frame less", strip_gif(8, 2, [{(0, 0): 1}], [RED]), idle, "walk"),
            ("the same count of cells in other directions", strip_gif(8, 4, [{(0, 0): 1}], [RED]), idle, "walk"),
        ):
            with self.subTest(shadows=label):
                with self.assertRaisesRegex(ShaderError, f"miffy: the {animation} sprite with shadows"):
                    sprite_shader.build_species("miffy", walk, idle, shaded_walk, shaded_idle)

    # Equivalence Class: 15 colors that each have a shade of their own — ShaderError that names the sprite, because 30 pairs do not fit
    def test_more_pairs_than_colors_fit_are_rejected(self):
        flat = [(value, 0, 0) for value in range(1, 16)]
        walk = sprite_gif(8, {position: position % 15 + 1 for position in range(30)}, flat)
        shaded = sprite_gif(8, {position: position % 15 + 1 + 15 * (position // 15) for position in range(30)}, flat + [(0, value, 0) for value in range(1, 16)])

        with self.assertRaisesRegex(ShaderError, "miffy.*30 colors"):
            sprite_shader.build_species("miffy", walk, walk, shaded, shaded)

    # Equivalence Class: a picture with shadows that does not decode — ShaderError that names the sprite and the animation
    def test_shadows_that_do_not_decode_name_the_sprite_and_the_animation(self):
        walk = sprite_gif(8, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "miffy: walk sprite with shadows"):
            sprite_shader.build_species("miffy", walk, walk, b"not a gif", walk)

    # Equivalence Class: an animation that does not decode — ShaderError that names the sprite and the animation
    def test_decode_failure_names_the_sprite_and_the_animation(self):
        walk = sprite_gif(8, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "eevee.*idle"):
            sprite_shader.build_species("eevee", walk, b"not a gif")


class PackPixelsTest(unittest.TestCase):
    # Equivalence Class: eight pixels — one word with the first pixel in the lowest four bits
    def test_eight_pixels_fill_one_word_from_the_low_bits(self):
        self.assertEqual(sprite_shader.pack_pixels((1, 2, 3, 4, 5, 6, 7, 8)), [0x87654321])

    # Boundary Value: one pixel more than fills a word — a second word with that pixel in its lowest four bits
    def test_ninth_pixel_starts_another_word(self):
        self.assertEqual(sprite_shader.pack_pixels((1, 2, 3, 4, 5, 6, 7, 8, 15)), [0x87654321, 0xF])


class LoadConfigTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self, text):
        path = self.directory / "pokemon.toml"
        path.write_text(text, encoding="utf-8")
        return sprite_shader.load_config(path, THEME)

    # Equivalence Class: every setting and two generation tables — the values, and the tables in file order
    def test_settings_and_generations_load_in_file_order(self):
        config = self.load(
            'scale = 2\nopacity = 0.5\nspeed = 30\nsegment = 12.5\ncontrast = 4.5\n\n'
            '[kanto]\nwalk = ["pikachu", "eevee"]\nfly = ["zubat"]\n\n'
            '[johto]\nwalk = ["pichu"]\n'
        )

        self.assertEqual(
            config,
            sprite_shader.Config(
                scale=2.0,
                opacity=0.5,
                speed=30.0,
                segment=12.5,
                contrast=4.5,
                generations=(
                    sprite_shader.Generation("kanto", ("pikachu", "eevee"), ("zubat",)),
                    sprite_shader.Generation("johto", ("pichu",), ()),
                ),
            ),
        )

    # Equivalence Class: no settings — scale 3, opacity 0.6, speed 24, segment 24, contrast 3
    def test_missing_settings_take_the_defaults(self):
        config = self.load('[kanto]\nfly = ["zubat"]\n')

        self.assertEqual(
            (config.scale, config.opacity, config.speed, config.segment, config.contrast),
            (3.0, 0.6, 24.0, 24.0, 3.0),
        )
        self.assertEqual(config.generations, (sprite_shader.Generation("kanto", (), ("zubat",)),))

    # Equivalence Class: names with uppercase letters, digits, and underscores — accepted
    def test_names_of_the_sprite_source_are_accepted(self):
        config = self.load('[gen-4_a]\nwalk = ["mimeJr", "nidoran_female", "porygon2"]\n')

        self.assertEqual(config.generations[0].name, "gen-4_a")
        self.assertEqual(config.generations[0].walk, ("mimeJr", "nidoran_female", "porygon2"))

    # Equivalence Class: opacity of exactly 1 — accepted
    def test_full_opacity_is_accepted(self):
        self.assertEqual(self.load('opacity = 1\n[kanto]\nwalk = ["pikachu"]\n').opacity, 1.0)

    # Equivalence Class: contrast of exactly 1, the lowest contrast ratio — accepted
    def test_contrast_of_one_is_accepted(self):
        self.assertEqual(self.load('contrast = 1\n[kanto]\nwalk = ["pikachu"]\n').contrast, 1.0)

    # Equivalence Class: an unknown top-level key — ShaderError that names the key
    def test_unknown_setting_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "scael"):
            self.load('scael = 2\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: an unknown key in a generation table — ShaderError that names the key
    def test_unknown_generation_key_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "swim"):
            self.load('[kanto]\nwalk = ["pikachu"]\nswim = ["magikarp"]\n')

    # Equivalence Class: no generation table — ShaderError
    def test_config_without_generations_is_rejected(self):
        with self.assertRaises(ShaderError):
            self.load("scale = 2\n")

    # Equivalence Class: a generation without any Pokémon — ShaderError that names the generation
    def test_empty_generation_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "kanto"):
            self.load("[kanto]\nwalk = []\nfly = []\n")

    # Equivalence Class: a Pokémon name with other characters — ShaderError that names the entry
    def test_unsafe_pokemon_name_is_rejected(self):
        for name in ("../etc", "mr mime", ""):
            with self.subTest(name=name), self.assertRaisesRegex(ShaderError, "walk"):
                self.load(f'[kanto]\nwalk = ["{name}"]\n')

    # Equivalence Class: a list entry that is not a string, or a value that is not a list — ShaderError
    def test_malformed_pokemon_list_is_rejected(self):
        for value in ("[1]", '"pikachu"'):
            with self.subTest(value=value), self.assertRaisesRegex(ShaderError, "walk"):
                self.load(f"[kanto]\nwalk = {value}\n")

    # Equivalence Class: a generation name that cannot be part of a file name — ShaderError
    def test_unsafe_generation_name_is_rejected(self):
        for name in ("gen 1", "../x", "a.b"):
            with self.subTest(name=name), self.assertRaises(ShaderError):
                self.load(f'["{name}"]\nwalk = ["pikachu"]\n')

    # Equivalence Class: a setting that is zero, negative, or not finite — ShaderError that names the setting
    def test_setting_that_is_not_positive_is_rejected(self):
        for value in ("0", "-1", "inf", "nan"):
            with self.subTest(value=value), self.assertRaisesRegex(ShaderError, "speed"):
                self.load(f'speed = {value}\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: a setting that is not a number — ShaderError that names the setting
    def test_setting_of_another_type_is_rejected(self):
        for value in ("true", '"3"'):
            with self.subTest(value=value), self.assertRaisesRegex(ShaderError, "scale"):
                self.load(f'scale = {value}\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: opacity above 1 — ShaderError that names the setting
    def test_opacity_above_one_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "opacity"):
            self.load('opacity = 1.5\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: contrast below 1, which no two colors have — ShaderError that names the setting
    def test_contrast_below_one_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "contrast"):
            self.load('contrast = 0.5\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: text that is not TOML — ShaderError that names the file
    def test_invalid_toml_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "pokemon.toml"):
            self.load("scale = \n")

    # Equivalence Class: a file that does not exist — ShaderError that names the file
    def test_missing_file_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "missing.toml"):
            sprite_shader.load_config(self.directory / "missing.toml", THEME)

    # Equivalence Class: a theme with other words — its messages use them, and none says Pokémon or generation
    def test_messages_use_the_words_of_the_theme(self):
        cases = {
            '[home]\nwalk = "miffy"\n': "list of character names",
            '[home]\nwalk = ["a b"]\n': "a character name has",
            "[home]\n": "no characters",
            "scale = 2\n": "no group table",
            '["a b"]\nwalk = ["miffy"]\n': "group name",
        }
        for text, words in cases.items():
            with self.subTest(text=text):
                path = self.directory / "miffy.toml"
                path.write_text(text, encoding="utf-8")

                with self.assertRaisesRegex(ShaderError, words) as caught:
                    sprite_shader.load_config(path, OTHER)

                self.assertNotIn("Pokémon", str(caught.exception))
                self.assertNotIn("generation", str(caught.exception))

    def load_for_github(self, text):
        path = self.directory / "miffy.toml"
        path.write_text(text, encoding="utf-8")
        return sprite_shader.load_config(path, GITHUB)

    # Equivalence Class: a theme without a fixed source, with a repository and a full commit — both are in the config
    def test_repository_and_commit_load(self):
        config = self.load_for_github(f'repository = "someone/sprites"\ncommit = "{SHA}"\n[home]\nwalk = ["bunny"]\n')

        self.assertEqual(config.repository, "someone/sprites")
        self.assertEqual(config.commit, SHA)

    # Equivalence Class: a theme without a fixed source, without one of the two source settings — ShaderError that names the missing one
    def test_missing_source_setting_is_rejected(self):
        settings = {"repository": 'repository = "someone/sprites"\n', "commit": f'commit = "{SHA}"\n'}
        for missing in settings:
            with self.subTest(missing=missing), self.assertRaisesRegex(ShaderError, f"no {missing}: "):
                present = "".join(line for key, line in settings.items() if key != missing)
                self.load_for_github(present + '[home]\nwalk = ["bunny"]\n')

    # Equivalence Class: a repository that is not owner/name, or not a string — ShaderError that names the setting
    def test_malformed_repository_is_rejected(self):
        for value in ('"sprites"', '"https://github.com/someone/sprites"', '"some one/sprites"', '"a/b/c"', "5"):
            with self.subTest(value=value), self.assertRaisesRegex(ShaderError, "repository must be"):
                self.load_for_github(f'repository = {value}\ncommit = "{SHA}"\n[home]\nwalk = ["bunny"]\n')

    # Equivalence Class: a commit that is not 40 lowercase hexadecimal digits, or not a string — ShaderError that names the setting
    def test_malformed_commit_is_rejected(self):
        for value in ('"abc123"', f'"{"A" * 40}"', f'"{"g" * 40}"', "40"):
            with self.subTest(value=value), self.assertRaisesRegex(ShaderError, "commit must be"):
                self.load_for_github(f'repository = "someone/sprites"\ncommit = {value}\n[home]\nwalk = ["bunny"]\n')

    # Equivalence Class: a theme with a fixed source — the source settings are unknown settings, and its config has none
    def test_fixed_source_rejects_the_source_settings(self):
        with self.assertRaisesRegex(ShaderError, "unknown setting 'repository'"):
            self.load('repository = "someone/sprites"\n[kanto]\nwalk = ["pikachu"]\n')

        config = self.load('[kanto]\nwalk = ["pikachu"]\n')
        self.assertIsNone(config.repository)
        self.assertIsNone(config.commit)

    # Equivalence Class: a list of balls and the three ball settings — the names in file order, and the values
    def test_ball_settings_load(self):
        config = self.load(
            'wobble = 12\nchase = 8.5\nswap = 120\nballs = ["poke-ball", "lapoke-ball", "ball-2"]\n'
            '[kanto]\nwalk = ["pikachu"]\n'
        )

        self.assertEqual((config.wobble, config.chase, config.swap), (12.0, 8.5, 120.0))
        self.assertEqual(config.balls, ("poke-ball", "lapoke-ball", "ball-2"))

    # Equivalence Class: no ball settings — wobble 11, chase 9, swap 300, no balls
    def test_missing_ball_settings_take_the_defaults(self):
        config = self.load('[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual((config.wobble, config.chase, config.swap, config.balls), (11.0, 9.0, 300.0, ()))

    # Equivalence Class: an empty list of balls — no balls
    def test_empty_ball_list_is_accepted(self):
        self.assertEqual(self.load('balls = []\n[kanto]\nwalk = ["pikachu"]\n').balls, ())

    # Equivalence Class: balls that is a string, or a table — ShaderError that asks for a list, and no generation of that name
    def test_balls_that_is_not_a_list_is_rejected(self):
        for config in ('balls = "poke-ball"\n[kanto]\nwalk = ["pikachu"]\n', '[kanto]\nwalk = ["pikachu"]\n\n[balls]\nwalk = ["eevee"]\n'):
            with self.subTest(config=config), self.assertRaisesRegex(ShaderError, "balls must be a list of item names"):
                self.load(config)

    # Equivalence Class: an entry that is not a string, or has other characters than a-z, 0-9, and the hyphen — ShaderError that names the entry
    def test_ball_name_with_other_characters_is_rejected(self):
        for entry in ("1", '"Poke-Ball"', '"poke_ball"', '"../x"', '""'):
            with self.subTest(entry=entry), self.assertRaisesRegex(ShaderError, "balls has .*an item name has lowercase"):
                self.load(f'balls = ["poke-ball", {entry}]\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: a ball listed twice — ShaderError that names the entry
    def test_repeated_ball_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "balls has 'poke-ball' twice"):
            self.load('balls = ["poke-ball", "great-ball", "poke-ball"]\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: wobble below 3 seconds, too short for three swings and the blink — ShaderError that names the setting
    def test_wobble_below_three_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "wobble must be 3 or more"):
            self.load('wobble = 2.9\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: wobble of exactly 3 — accepted
    def test_wobble_of_three_is_accepted(self):
        self.assertEqual(self.load('wobble = 3\n[kanto]\nwalk = ["pikachu"]\n').wobble, 3.0)

    # Equivalence Class: a ball setting that is zero, negative, not finite, or not a number — ShaderError that names the setting
    def test_ball_setting_that_is_not_a_positive_number_is_rejected(self):
        for key in ("wobble", "chase", "swap"):
            for value in ("0", "-1", "inf", "nan", "true", '"3"'):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(ShaderError, f"{key} must be a number above 0"):
                        self.load(f'{key} = {value}\n[kanto]\nwalk = ["pikachu"]\n')

    # Equivalence Class: a theme without balls — balls, wobble, chase, and swap are unknown settings
    def test_ball_settings_are_unknown_to_a_theme_without_balls(self):
        path = self.directory / "miffy.toml"
        for setting in ('balls = ["poke-ball"]', "wobble = 11", "chase = 9", "swap = 300"):
            path.write_text(f'{setting}\n[home]\nwalk = ["bunny"]\n', encoding="utf-8")
            with self.subTest(setting=setting), self.assertRaisesRegex(ShaderError, "unknown setting"):
                sprite_shader.load_config(path, OTHER)

    # Equivalence Class: a table named balls in a theme without balls — a group of that name, as before
    def test_table_named_balls_is_a_group_in_a_theme_without_balls(self):
        path = self.directory / "miffy.toml"
        path.write_text('[balls]\nwalk = ["bunny"]\n', encoding="utf-8")

        config = sprite_shader.load_config(path, OTHER)

        self.assertEqual(config.generations, (sprite_shader.Generation("balls", ("bunny",), ()),))
        self.assertEqual(config.balls, ())


class DetectPlatformTest(unittest.TestCase):
    # Equivalence Class: Linux without a Ghostty config dump — linear colors, Y axis up
    def test_linux_defaults_to_linear_colors_and_y_up(self):
        self.assertEqual(
            sprite_shader.detect_platform("linux", None),
            sprite_shader.Platform(linear=True, y_down=False),
        )

    # Equivalence Class: macOS without a Ghostty config dump — native colors, Y axis down
    def test_macos_defaults_to_native_colors_and_y_down(self):
        self.assertEqual(
            sprite_shader.detect_platform("darwin", None),
            sprite_shader.Platform(linear=False, y_down=True),
        )

    # Equivalence Class: a config dump without alpha-blending — the default of the system
    def test_dump_without_alpha_blending_keeps_the_system_default(self):
        dump = "font-size = 12\ntheme = GitHub Dark\n"

        self.assertTrue(sprite_shader.detect_platform("linux", dump).linear)
        self.assertFalse(sprite_shader.detect_platform("darwin", dump).linear)

    # Equivalence Class: alpha-blending = native on Linux — native colors, Y axis still up
    def test_native_blending_on_linux_turns_linear_colors_off(self):
        self.assertEqual(
            sprite_shader.detect_platform("linux", "font-size = 12\nalpha-blending = native\n"),
            sprite_shader.Platform(linear=False, y_down=False),
        )

    # Equivalence Class: a linear alpha-blending value on macOS — linear colors, Y axis still down
    def test_linear_blending_on_macos_turns_linear_colors_on(self):
        for value in ("linear", "linear-corrected"):
            with self.subTest(value=value):
                self.assertEqual(
                    sprite_shader.detect_platform("darwin", f"alpha-blending = {value}\n"),
                    sprite_shader.Platform(linear=True, y_down=True),
                )


class ReadGhosttyConfigTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def executable(self, name, body):
        path = self.directory / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return str(path)

    # Equivalence Class: an executable that prints the config for +show-config — the printed text
    def test_output_of_show_config_is_returned(self):
        ghostty = self.executable("ghostty", '[ "$1" = +show-config ] && echo "alpha-blending = native"')

        self.assertEqual(sprite_shader.read_ghostty_config([ghostty]), "alpha-blending = native\n")

    # Equivalence Class: an executable that is missing, then one that works — the output of the second
    def test_missing_executable_falls_through_to_the_next(self):
        ghostty = self.executable("ghostty", "echo second")

        self.assertEqual(
            sprite_shader.read_ghostty_config([str(self.directory / "absent"), ghostty]), "second\n"
        )

    # Equivalence Class: an executable that exits with an error — None
    def test_failing_executable_gives_none(self):
        ghostty = self.executable("ghostty", "echo broken; exit 1")

        self.assertIsNone(sprite_shader.read_ghostty_config([ghostty]))

    # Equivalence Class: no executable at all — None
    def test_no_executable_gives_none(self):
        self.assertIsNone(sprite_shader.read_ghostty_config([]))


def source_url(folder, name, kind):
    return f"{SOURCE}/{folder}/{name}/default_{kind}_8fps.gif"


WALK = sprite_gif(8, {0: 1}, [RED])
IDLE = sprite_gif(8, {1: 1}, [RED])
SHADED_WALK = sprite_gif(8, {0: 1, 2: 2}, [RED, GREEN])
SHADED_IDLE = sprite_gif(8, {1: 1, 3: 2}, [RED, GREEN])
SHADED_SOURCE = dataclasses.replace(
    POKEMON_SOURCE, shaded_urls=(f"{SOURCE}/shaded/{{name}}/default_{{kind}}_8fps.gif",)
)


def shaded_url(name, kind):
    return f"{SOURCE}/shaded/{name}/default_{kind}_8fps.gif"


class FetchSpritesTest(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cache"
        self.requested = []

    def downloader(self, files):
        def download(url):
            self.requested.append(url)
            return files.get(url)

        return download

    # Equivalence Class: both sprites in the cache — returned without a download
    def test_cached_sprites_need_no_download(self):
        self.cache.mkdir()
        (self.cache / "pikachu_walk.gif").write_bytes(b"walk")
        (self.cache / "pikachu_idle.gif").write_bytes(b"idle")

        sprites = sprite_shader.fetch_sprites("pikachu", self.cache, self.downloader({}), POKEMON_SOURCE)

        self.assertEqual(sprites, (b"walk", b"idle"))
        self.assertEqual(self.requested, [])

    # Equivalence Class: a Pokémon in the second source folder — downloaded from that folder and saved in the cache
    def test_sprites_come_from_the_first_folder_that_has_the_pokemon(self):
        files = {source_url("gen2", "pichu", "walk"): WALK, source_url("gen2", "pichu", "idle"): IDLE}

        sprites = sprite_shader.fetch_sprites("pichu", self.cache, self.downloader(files), POKEMON_SOURCE)

        self.assertEqual(sprites, (WALK, IDLE))
        self.assertEqual(
            self.requested,
            [source_url("gen1", "pichu", "walk"), source_url("gen2", "pichu", "walk"), source_url("gen2", "pichu", "idle")],
        )
        self.assertEqual((self.cache / "pichu_walk.gif").read_bytes(), WALK)
        self.assertEqual((self.cache / "pichu_idle.gif").read_bytes(), IDLE)

    # Equivalence Class: a downloaded walk sprite that is a strip of directions — a usable GIF, saved in the cache
    def test_walk_strip_is_a_usable_download(self):
        strip = strip_gif(8, 3, [{(0, 0): 1}], [RED])
        files = {source_url("gen1", "miffy", "walk"): strip, source_url("gen1", "miffy", "idle"): IDLE}

        sprites = sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), POKEMON_SOURCE)

        self.assertEqual(sprites, (strip, IDLE))
        self.assertEqual((self.cache / "miffy_walk.gif").read_bytes(), strip)

    # Equivalence Class: a downloaded idle sprite that is a strip — ShaderError that names the idle sprite, and nothing in the cache
    def test_idle_strip_is_no_usable_download(self):
        strip = strip_gif(8, 3, [{(0, 0): 1}], [RED])
        files = {source_url("gen1", "miffy", "walk"): WALK, source_url("gen1", "miffy", "idle"): strip}

        with self.assertRaisesRegex(ShaderError, "miffy: the downloaded idle sprite is not a usable GIF"):
            sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), POKEMON_SOURCE)

        self.assertFalse(self.cache.exists())

    # Equivalence Class: a cache with only the walk sprite — both sprites come from the source again
    def test_half_a_cache_is_downloaded_again(self):
        self.cache.mkdir()
        (self.cache / "pichu_walk.gif").write_bytes(b"stale")
        files = {source_url("gen1", "pichu", "walk"): WALK, source_url("gen1", "pichu", "idle"): IDLE}

        sprites = sprite_shader.fetch_sprites("pichu", self.cache, self.downloader(files), POKEMON_SOURCE)

        self.assertEqual(sprites, (WALK, IDLE))
        self.assertEqual((self.cache / "pichu_walk.gif").read_bytes(), WALK)

    # Equivalence Class: a Pokémon in no source folder — ShaderError that names it, after one try for each folder
    def test_unknown_pokemon_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "missingno"):
            sprite_shader.fetch_sprites("missingno", self.cache, self.downloader({}), POKEMON_SOURCE)

        self.assertEqual(
            self.requested,
            [source_url(folder, "missingno", "walk") for folder in ("gen1", "gen2", "gen3", "gen4", "gen5")],
        )

    # Equivalence Class: a walk sprite without its idle sprite — ShaderError that names the Pokémon, nothing cached
    def test_walk_without_idle_is_rejected(self):
        files = {source_url("gen1", "pikachu", "walk"): WALK}

        with self.assertRaisesRegex(ShaderError, "pikachu"):
            sprite_shader.fetch_sprites("pikachu", self.cache, self.downloader(files), POKEMON_SOURCE)

        self.assertFalse((self.cache / "pikachu_walk.gif").exists())

    # Equivalence Class: a download that is cut off or is not a GIF — ShaderError that names the Pokémon, nothing cached
    def test_download_that_does_not_decode_is_not_cached(self):
        for damaged in (IDLE[:20], b"<html>404</html>", b""):
            with self.subTest(damaged=damaged):
                files = {source_url("gen1", "pikachu", "walk"): WALK, source_url("gen1", "pikachu", "idle"): damaged}

                with self.assertRaisesRegex(ShaderError, "pikachu.*idle"):
                    sprite_shader.fetch_sprites("pikachu", self.cache, self.downloader(files), POKEMON_SOURCE)

                self.assertFalse((self.cache / "pikachu_walk.gif").exists())
                self.assertFalse((self.cache / "pikachu_idle.gif").exists())

    # Equivalence Class: a source that also has the sprites with shadows — four GIFs, the flat ones first, all saved in the cache
    def test_source_with_shadows_gives_four_sprites(self):
        files = {
            source_url("gen1", "miffy", "walk"): WALK,
            source_url("gen1", "miffy", "idle"): IDLE,
            shaded_url("miffy", "walk"): SHADED_WALK,
            shaded_url("miffy", "idle"): SHADED_IDLE,
        }

        sprites = sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), SHADED_SOURCE)

        self.assertEqual(sprites, (WALK, IDLE, SHADED_WALK, SHADED_IDLE))
        self.assertEqual(self.requested, list(files))
        self.assertEqual((self.cache / "miffy_walk_shaded.gif").read_bytes(), SHADED_WALK)
        self.assertEqual((self.cache / "miffy_idle_shaded.gif").read_bytes(), SHADED_IDLE)
        self.assertEqual((self.cache / "miffy_walk.gif").read_bytes(), WALK)

    # Equivalence Class: the four sprites of a source with shadows in the cache — returned without a download
    def test_cached_sprites_with_shadows_need_no_download(self):
        self.cache.mkdir()
        for kind in ("walk", "idle", "walk_shaded", "idle_shaded"):
            (self.cache / f"miffy_{kind}.gif").write_bytes(kind.encode())

        sprites = sprite_shader.fetch_sprites("miffy", self.cache, self.downloader({}), SHADED_SOURCE)

        self.assertEqual(sprites, (b"walk", b"idle", b"walk_shaded", b"idle_shaded"))
        self.assertEqual(self.requested, [])

    # Equivalence Class: a cache with the flat sprites only, and a source that has shadows — all four come from the source again
    def test_cache_without_the_shadows_is_downloaded_again(self):
        self.cache.mkdir()
        (self.cache / "miffy_walk.gif").write_bytes(b"stale")
        (self.cache / "miffy_idle.gif").write_bytes(b"stale")
        files = {
            source_url("gen1", "miffy", "walk"): WALK,
            source_url("gen1", "miffy", "idle"): IDLE,
            shaded_url("miffy", "walk"): SHADED_WALK,
            shaded_url("miffy", "idle"): SHADED_IDLE,
        }

        sprites = sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), SHADED_SOURCE)

        self.assertEqual(sprites, (WALK, IDLE, SHADED_WALK, SHADED_IDLE))
        self.assertEqual((self.cache / "miffy_walk.gif").read_bytes(), WALK)

    # Equivalence Class: a source with shadows that lacks one of the two sprites with shadows — ShaderError that names the sprite and its shadows, nothing cached
    def test_missing_sprite_with_shadows_is_rejected(self):
        for missing in ("walk", "idle"):
            with self.subTest(missing=missing):
                files = {
                    source_url("gen1", "miffy", "walk"): WALK,
                    source_url("gen1", "miffy", "idle"): IDLE,
                    shaded_url("miffy", "walk"): SHADED_WALK,
                    shaded_url("miffy", "idle"): SHADED_IDLE,
                }
                del files[shaded_url("miffy", missing)]

                with self.assertRaisesRegex(ShaderError, "miffy: .*with shadows"):
                    sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), SHADED_SOURCE)

                self.assertFalse(self.cache.exists())

    # Equivalence Class: a sprite with shadows that is not a GIF — ShaderError that names the sprite and its shadows, nothing cached
    def test_sprite_with_shadows_that_does_not_decode_is_not_cached(self):
        files = {
            source_url("gen1", "miffy", "walk"): WALK,
            source_url("gen1", "miffy", "idle"): IDLE,
            shaded_url("miffy", "walk"): SHADED_WALK,
            shaded_url("miffy", "idle"): b"<html>404</html>",
        }

        with self.assertRaisesRegex(ShaderError, "miffy: the downloaded idle sprite with shadows is not a usable GIF"):
            sprite_shader.fetch_sprites("miffy", self.cache, self.downloader(files), SHADED_SOURCE)

        self.assertFalse(self.cache.exists())

    # Equivalence Class: a download that fails on the second sprite — the error reaches the caller, nothing cached
    def test_download_failure_leaves_no_partial_cache(self):
        def download(url):
            if "idle" in url:
                raise ShaderError("offline")
            return WALK

        with self.assertRaisesRegex(ShaderError, "offline"):
            sprite_shader.fetch_sprites("pikachu", self.cache, download, POKEMON_SOURCE)

        self.assertFalse((self.cache / "pikachu_walk.gif").exists())


class DownloadTest(unittest.TestCase):
    def setUp(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/sprite.gif":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"GIF89a-bytes")
                elif self.path == "/large.gif":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(bytes((1 << 20) + 1))
                elif self.path == "/garbled.gif":
                    self.wfile.write(b"this is not HTTP\r\n\r\n")
                else:
                    self.send_error(404 if self.path == "/missing.gif" else 500)

            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    # Equivalence Class: a file that the server has — its bytes
    def test_existing_file_is_returned(self):
        self.assertEqual(sprite_shader.download(f"{self.base}/sprite.gif"), b"GIF89a-bytes")

    # Equivalence Class: HTTP 404 — None
    def test_missing_file_gives_none(self):
        self.assertIsNone(sprite_shader.download(f"{self.base}/missing.gif"))

    # Equivalence Class: another HTTP error — ShaderError that names the URL
    def test_server_error_is_reported(self):
        with self.assertRaisesRegex(ShaderError, "broken.gif"):
            sprite_shader.download(f"{self.base}/broken.gif")

    # Equivalence Class: a reply that is not HTTP — ShaderError that names the URL
    def test_reply_that_is_not_http_is_reported(self):
        with self.assertRaisesRegex(ShaderError, "garbled.gif"):
            sprite_shader.download(f"{self.base}/garbled.gif")

    # Equivalence Class: a response above one mebibyte — ShaderError
    def test_oversized_file_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "large.gif"):
            sprite_shader.download(f"{self.base}/large.gif")

    # Equivalence Class: a server that does not answer — ShaderError that names the URL
    def test_unreachable_server_is_reported(self):
        with self.assertRaisesRegex(ShaderError, "127.0.0.1:1/sprite.gif"):
            sprite_shader.download("http://127.0.0.1:1/sprite.gif")


GH_URL = "https://api.github.com/repos/someone/sprites/contents/sprites/bunny/walk.gif?ref=" + "a" * 40
GH_NOT_FOUND = (1, b'{"message":"Not Found"}', b"gh: Not Found (HTTP 404)\n")


class FakeGh:
    def __init__(self, *results):
        self.results = list(results)
        self.commands = []
        self.options = []

    def __call__(self, command, **options):
        self.commands.append(command)
        self.options.append(options)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        returncode, stdout, stderr = result
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)


class GhDownloadTest(unittest.TestCase):
    # Equivalence Class: gh prints the file — its bytes, asked for with the raw media type and a timeout
    def test_file_comes_back_as_bytes(self):
        gh = FakeGh((0, b"GIF89a", b""))

        data = sprite_shader.gh_download(GH_URL, executable="gh", run=gh)

        self.assertEqual(data, b"GIF89a")
        self.assertEqual(gh.commands, [["gh", "api", "-H", "Accept: application/vnd.github.raw", GH_URL]])
        self.assertIs(gh.options[0]["capture_output"], True)
        self.assertEqual(gh.options[0]["timeout"], sprite_shader.GH_TIMEOUT)

    # Equivalence Class: 404 for the file in a repository that gh can read — None, after one look at the repository
    def test_missing_file_in_a_readable_repository_is_none(self):
        gh = FakeGh(GH_NOT_FOUND, (0, b"{}", b""))

        self.assertIsNone(sprite_shader.gh_download(GH_URL, executable="gh", run=gh))
        self.assertEqual(gh.commands[1], ["gh", "api", "https://api.github.com/repos/someone/sprites"])

    # Equivalence Class: a URL that is not a file of a repository on api.github.com — ShaderError that names it, and gh does not run
    def test_url_outside_the_github_api_is_an_error(self):
        for url in ("https://example.com/sprites/bunny/walk.gif", "https://api.github.com/users/someone"):
            with self.subTest(url=url):
                gh = FakeGh(GH_NOT_FOUND, GH_NOT_FOUND)

                with self.assertRaisesRegex(ShaderError, url) as caught:
                    sprite_shader.gh_download(url, executable="gh", run=gh)

                self.assertNotIsInstance(caught.exception, sprite_shader.SourceUnavailable)
                self.assertEqual(gh.commands, [])

    # Equivalence Class: 404 for the file and for its repository — SourceUnavailable that names the repository
    def test_unreadable_repository_is_unavailable(self):
        gh = FakeGh(GH_NOT_FOUND, GH_NOT_FOUND)

        with self.assertRaisesRegex(sprite_shader.SourceUnavailable, "someone/sprites"):
            sprite_shader.gh_download(GH_URL, executable="gh", run=gh)

    # Equivalence Class: gh without a login, exit 4 — SourceUnavailable that says gh auth login, after one call
    def test_missing_login_is_unavailable(self):
        gh = FakeGh((4, b"", b"To get started with GitHub CLI, please run:  gh auth login\n"))

        with self.assertRaisesRegex(sprite_shader.SourceUnavailable, "gh auth login"):
            sprite_shader.gh_download(GH_URL, executable="gh", run=gh)

        self.assertEqual(len(gh.commands), 1)

    # Equivalence Class: no gh on the PATH — SourceUnavailable, and nothing runs
    def test_missing_gh_is_unavailable(self):
        gh = FakeGh()

        with mock.patch.object(sprite_shader.shutil, "which", return_value=None):
            with self.assertRaises(sprite_shader.SourceUnavailable) as caught:
                sprite_shader.gh_download(GH_URL, run=gh)

        self.assertEqual(
            str(caught.exception),
            "gh is not on the PATH: install gh, run gh auth login, then ghostty/apply.sh again",
        )

        self.assertEqual(gh.commands, [])

    # Equivalence Class: gh found on the PATH — that executable runs
    def test_gh_of_the_path_runs(self):
        gh = FakeGh((0, b"GIF89a", b""))

        with mock.patch.object(sprite_shader.shutil, "which", return_value="/opt/bin/gh"):
            sprite_shader.gh_download(GH_URL, run=gh)

        self.assertEqual(gh.commands[0][0], "/opt/bin/gh")

    # Equivalence Class: another HTTP error for the file, or for the repository after a 404 — ShaderError with the words of gh, not SourceUnavailable
    def test_other_failures_are_errors(self):
        server_error = (1, b"", b"gh: Server Error (HTTP 500)\n")
        for results in ((server_error,), (GH_NOT_FOUND, server_error)):
            with self.subTest(calls=len(results)):
                with self.assertRaisesRegex(ShaderError, "HTTP 500") as caught:
                    sprite_shader.gh_download(GH_URL, executable="gh", run=FakeGh(*results))

                self.assertNotIsInstance(caught.exception, sprite_shader.SourceUnavailable)
                self.assertIn(GH_URL, str(caught.exception))

    # Equivalence Class: gh that runs too long or cannot start — ShaderError that names the URL
    def test_timeout_and_os_errors_are_errors(self):
        for failure in (subprocess.TimeoutExpired("gh", 20), OSError("boom")):
            with self.subTest(failure=type(failure).__name__):
                with self.assertRaisesRegex(ShaderError, "repos/someone/sprites") as caught:
                    sprite_shader.gh_download(GH_URL, executable="gh", run=FakeGh(failure))

                self.assertNotIsInstance(caught.exception, sprite_shader.SourceUnavailable)

    # Equivalence Class: a file over the download limit — ShaderError
    def test_oversized_file_is_an_error(self):
        gh = FakeGh((0, b"x" * (sprite_shader.MAX_DOWNLOAD_BYTES + 1), b""))

        with self.assertRaisesRegex(ShaderError, "more than"):
            sprite_shader.gh_download(GH_URL, executable="gh", run=gh)

    # Equivalence Class: SourceUnavailable — a ShaderError, so callers that catch ShaderError still see it
    def test_unavailable_is_a_shader_error(self):
        self.assertTrue(issubclass(sprite_shader.SourceUnavailable, ShaderError))


class DecodePngTest(unittest.TestCase):
    # Equivalence Class: indexed colors at each bit depth, with padding bits at the end of a row — the palette colors row by row
    def test_indexed_pixels_decode_at_each_bit_depth(self):
        palette = [RED, GREEN, BLUE, WHITE]
        two_colors = [[0, 1, 1, 0, 1], [1, 0, 0, 1, 0], [1, 1, 1, 1, 1]]
        four_colors = [[0, 1, 2, 3, 0], [3, 2, 1, 0, 3], [1, 1, 2, 2, 3]]
        for depth, rows in ((1, two_colors), (2, four_colors), (4, four_colors), (8, four_colors)):
            with self.subTest(depth=depth):
                decoded = sprite_shader.decode_png(make_png(5, 3, rows, depth=depth, palette=palette))

                self.assertEqual(decoded, (5, 3, [palette[index] for row in rows for index in row]))

    # Equivalence Class: RGBA with 8 bits for each channel — the colors row by row
    def test_rgba_pixels_decode(self):
        rows = [
            [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)],
            [(255, 255, 255, 255), (1, 2, 3, 255), (4, 5, 6, 255)],
        ]

        decoded = sprite_shader.decode_png(make_png(3, 2, rows, color_type=6))

        self.assertEqual(decoded, (3, 2, [RED, GREEN, BLUE, WHITE, (1, 2, 3), (4, 5, 6)]))

    # Equivalence Class: each of the five filter types on every row — the pixels before the filter
    def test_each_filter_type_is_undone(self):
        palette = [(value, 255 - value, value // 2) for value in range(16)]
        indexes = varied(8, 16)
        indexed = [indexes[start:start + 8] for start in range(0, 64, 8)]
        values = varied(16, 256)
        colors = [tuple(values[position * 4:position * 4 + 3]) for position in range(64)]
        rgba = [[(*color, 255) for color in colors[start:start + 8]] for start in range(0, 64, 8)]
        for filter_type in range(5):
            with self.subTest(filter_type=filter_type, colors="indexed"):
                data = make_png(8, 8, indexed, palette=palette, filters=[filter_type] * 8)

                self.assertEqual(sprite_shader.decode_png(data)[2], [palette[index] for index in indexes])
            with self.subTest(filter_type=filter_type, colors="rgba"):
                data = make_png(8, 8, rgba, color_type=6, filters=[filter_type] * 8)

                self.assertEqual(sprite_shader.decode_png(data)[2], colors)

    # Equivalence Class: files that ffmpeg wrote with the sub, up, average, and Paeth filters — the pixels of the source image
    def test_files_of_another_encoder_decode(self):
        values = varied(16, 256)
        source = [tuple(values[position * 4:position * 4 + 3]) for position in range(64)]
        self.assertEqual(sorted(PNGS_WRITTEN_BY_FFMPEG), ["average", "paeth", "sub", "up"])
        for name, encoded in PNGS_WRITTEN_BY_FFMPEG.items():
            with self.subTest(filter=name):
                self.assertEqual(sprite_shader.decode_png(base64.b64decode(encoded)), (8, 8, source))

    # Equivalence Class: palette entries with alpha 0, 127, 128, and 255 — None below 128, the color from 128 up
    def test_palette_alpha_below_128_is_transparent(self):
        data = make_png(4, 1, [[0, 1, 2, 3]], palette=[RED, GREEN, BLUE, WHITE], alpha=[0, 127, 128, 255])

        self.assertEqual(sprite_shader.decode_png(data)[2], [None, None, BLUE, WHITE])

    # Equivalence Class: a tRNS chunk shorter than the palette, or no tRNS chunk — the entries without alpha are opaque
    def test_palette_entries_without_alpha_are_opaque(self):
        short = make_png(3, 1, [[0, 1, 2]], palette=[RED, GREEN, BLUE], alpha=[0])
        absent = make_png(3, 1, [[0, 1, 2]], palette=[RED, GREEN, BLUE])

        self.assertEqual(sprite_shader.decode_png(short)[2], [None, GREEN, BLUE])
        self.assertEqual(sprite_shader.decode_png(absent)[2], [RED, GREEN, BLUE])

    # Equivalence Class: RGBA pixels with alpha 127 and 128 — None and the color
    def test_rgba_alpha_below_128_is_transparent(self):
        data = make_png(2, 1, [[(255, 0, 0, 127), (0, 255, 0, 128)]], color_type=6)

        self.assertEqual(sprite_shader.decode_png(data)[2], [None, GREEN])

    # Equivalence Class: image data split over three IDAT chunks — the same pixels as from one chunk
    def test_split_image_data_is_joined(self):
        palette = [RED, GREEN, BLUE, WHITE]
        indexes = varied(8, 4)
        rows = [indexes[start:start + 8] for start in range(0, 64, 8)]

        data = make_png(8, 8, rows, palette=palette, idat_parts=3)

        self.assertEqual(data.count(b"IDAT"), 3)
        self.assertEqual(sprite_shader.decode_png(data)[2], [palette[index] for index in indexes])

    # Equivalence Class: image data that inflates to 64 MiB for an icon of one pixel — the decoder stops after the rows of the icon
    def test_image_data_beyond_the_rows_is_not_inflated(self):
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0))
        palette = png_chunk(b"PLTE", bytes(RED))
        image = png_chunk(b"IDAT", zlib.compress(bytes(64 << 20)))
        data = PNG_SIGNATURE + header + palette + image + png_chunk(b"IEND", b"")

        tracemalloc.start()
        try:
            decoded = sprite_shader.decode_png(data)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertEqual(decoded, (1, 1, [RED]))
        self.assertLess(peak, 1 << 20)

    # Equivalence Class: a 32 by 32 icon, the largest size — accepted
    def test_largest_icon_is_accepted(self):
        data = make_png(32, 32, [[0] * 32] * 32, palette=[RED])

        self.assertEqual(sprite_shader.decode_png(data), (32, 32, [RED] * 1024))

    # Equivalence Class: data without the PNG signature — ShaderError
    def test_data_that_is_not_a_png_is_rejected(self):
        for data in (b"GIF89a", b""):
            with self.subTest(data=data), self.assertRaisesRegex(ShaderError, "not a PNG file"):
                sprite_shader.decode_png(data)

    # Equivalence Class: grayscale, RGB, gray with alpha, 16-bit channels, or interlaced rows — ShaderError
    def test_unsupported_formats_are_rejected(self):
        files = {
            "grayscale": make_png(1, 1, [[(0,)]], color_type=0),
            "rgb": make_png(1, 1, [[(1, 2, 3)]], color_type=2),
            "gray with alpha": make_png(1, 1, [[(0, 255)]], color_type=4),
            "16-bit rgba": make_png(1, 1, [[(1, 2, 3, 65535)]], color_type=6, depth=16),
            "16-bit palette": make_png(1, 1, [[0]], depth=16, palette=[RED]),
            "interlaced": make_png(1, 1, [[0]], palette=[RED], interlace=1),
        }
        for name, data in files.items():
            with self.subTest(name=name), self.assertRaisesRegex(ShaderError, "unsupported PNG format"):
                sprite_shader.decode_png(data)

    # Equivalence Class: a width or height of 0 or above 32 — ShaderError that names the size
    def test_icons_outside_the_size_limit_are_rejected(self):
        for width, height in ((33, 1), (1, 33), (0, 1)):
            data = make_png(width, height, [[0] * width] * height, palette=[RED])
            with self.subTest(size=(width, height)):
                with self.assertRaisesRegex(ShaderError, f"unsupported icon size {width}x{height}"):
                    sprite_shader.decode_png(data)

    # Equivalence Class: image data that is not a zlib stream, an unknown filter type, a pixel outside the palette — ShaderError
    def test_corrupt_image_data_is_rejected(self):
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0))
        palette = png_chunk(b"PLTE", bytes(RED))
        files = {
            "not zlib": PNG_SIGNATURE + header + palette + png_chunk(b"IDAT", b"not zlib") + png_chunk(b"IEND", b""),
            "filter type 5": make_png(1, 1, [[0]], palette=[RED], filters=[5]),
            "pixel outside the palette": make_png(1, 1, [[2]], palette=[RED, GREEN]),
            "no palette": make_png(1, 1, [[0]]),
        }
        for name, data in files.items():
            with self.subTest(name=name), self.assertRaisesRegex(ShaderError, "corrupt PNG file"):
                sprite_shader.decode_png(data)

    # Equivalence Class: fewer pixel rows than the header says, no image data, or no header — ShaderError
    def test_missing_data_is_rejected(self):
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0))
        palette = png_chunk(b"PLTE", bytes(RED))
        image = png_chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        end = png_chunk(b"IEND", b"")
        files = {
            "rows": make_png(1, 3, [[0], [0]], palette=[RED]),
            "no image data": PNG_SIGNATURE + header + palette + end,
            "no header": PNG_SIGNATURE + palette + image + end,
        }
        for name, data in files.items():
            with self.subTest(name=name), self.assertRaisesRegex(ShaderError, "truncated PNG file"):
                sprite_shader.decode_png(data)

    # Equivalence Class: a file cut off in the header, in a chunk, or between two IDAT chunks — ShaderError
    def test_cut_off_file_is_rejected(self):
        indexes = varied(8, 4)
        rows = [indexes[start:start + 8] for start in range(0, 64, 8)]
        data = make_png(8, 8, rows, palette=[RED, GREEN, BLUE, WHITE], idat_parts=2)
        second_image_chunk = data.rindex(b"IDAT") - 4
        for length in (9, 20, len(data) // 2, second_image_chunk):
            with self.subTest(length=length):
                with self.assertRaisesRegex(ShaderError, "truncated PNG file|corrupt PNG file"):
                    sprite_shader.decode_png(data[:length])


class ReduceColorsTest(unittest.TestCase):
    # Equivalence Class: as many colors as the limit — every pixel keeps its color
    def test_colors_within_the_limit_stay(self):
        pixels = [(value, 0, 0) for value in range(15)] + [None, (3, 0, 0)]

        self.assertEqual(sprite_shader.reduce_colors(pixels, 15), pixels)

    # Equivalence Class: four colors in two pairs along the red channel, limit 2 — each pair becomes its mean
    def test_colors_are_cut_at_the_median_of_the_widest_channel(self):
        pixels = [(0, 0, 0), (210, 0, 0), (10, 0, 0), (200, 0, 0)]

        self.assertEqual(sprite_shader.reduce_colors(pixels, 2), [(5, 0, 0), (205, 0, 0), (5, 0, 0), (205, 0, 0)])

    # Equivalence Class: a wider range in green than in red — the cut follows the green channel
    def test_cut_follows_the_channel_with_the_widest_range(self):
        pixels = [(0, 0, 0), (10, 200, 0), (20, 0, 0), (30, 200, 0)]

        self.assertEqual(
            sprite_shader.reduce_colors(pixels, 2), [(10, 0, 0), (20, 200, 0), (10, 0, 0), (20, 200, 0)]
        )

    # Equivalence Class: one color with most of the pixels — the cut is at the median pixel, not the median color
    def test_cut_is_at_the_median_pixel(self):
        often_first = [(0, 0, 0)] * 5 + [(100, 0, 0), (200, 0, 0)]
        often_last = [(0, 0, 0), (100, 0, 0)] + [(200, 0, 0)] * 5

        self.assertEqual(sprite_shader.reduce_colors(often_first, 2), [(0, 0, 0)] * 5 + [(150, 0, 0)] * 2)
        self.assertEqual(sprite_shader.reduce_colors(often_last, 2), [(50, 0, 0)] * 2 + [(200, 0, 0)] * 5)

    # Equivalence Class: a limit of 3 with one narrow and one wide group after the first cut — the wide group is cut again
    def test_widest_group_is_cut_next(self):
        pixels = [(0, 0, 0), (10, 0, 0), (100, 0, 0), (240, 0, 0)]

        self.assertEqual(
            sprite_shader.reduce_colors(pixels, 3), [(5, 0, 0), (5, 0, 0), (100, 0, 0), (240, 0, 0)]
        )

    # Equivalence Class: a group with unequal pixel counts, and a mean that ends in .5 — the weighted mean, rounded half up
    def test_group_color_is_the_weighted_mean(self):
        self.assertEqual(sprite_shader.reduce_colors([(0, 0, 0)] * 3 + [(40, 0, 0)], 1), [(10, 0, 0)] * 4)
        self.assertEqual(sprite_shader.reduce_colors([(0, 0, 0), (5, 0, 0)], 1), [(3, 0, 0)] * 2)

    # Equivalence Class: forty colors with transparent pixels between them, limit 15 — at most 15 colors, transparent pixels stay
    def test_many_colors_fit_the_limit(self):
        pixels = [None] + [(value * 6, 0, 0) for value in range(40)] + [None] + [(value * 6, 0, 0) for value in range(40)]

        reduced = sprite_shader.reduce_colors(pixels, 15)

        self.assertEqual(len(reduced), 82)
        self.assertEqual([position for position, pixel in enumerate(reduced) if pixel is None], [0, 41])
        self.assertEqual(len({pixel for pixel in reduced if pixel is not None}), 15)
        self.assertEqual(reduced[1:41], reduced[42:])
        self.assertEqual(sprite_shader.reduce_colors(pixels, 15), reduced)

    # Equivalence Class: twenty reddish and twenty bluish colors, limit 2 — one red and one blue color
    def test_two_clusters_become_two_colors(self):
        reddish = [(200 + value, 0, value) for value in range(20)]
        bluish = [(value, 0, 200 + value) for value in range(20)]

        reduced = sprite_shader.reduce_colors(reddish + bluish, 2)

        self.assertEqual(len(set(reduced[:20])), 1)
        self.assertEqual(len(set(reduced[20:])), 1)
        self.assertGreater(reduced[0][0], reduced[0][2])
        self.assertGreater(reduced[20][2], reduced[20][0])

    # Equivalence Class: no opaque pixel, or no pixel at all — returned as it is
    def test_transparent_pixels_stay(self):
        self.assertEqual(sprite_shader.reduce_colors([None, None], 15), [None, None])
        self.assertEqual(sprite_shader.reduce_colors([], 15), [])


def icon_png(width, height, colored, palette):
    rows = [[0] * width for _ in range(height)]
    for (x, y), index in colored.items():
        rows[y][x] = index
    return make_png(width, height, rows, palette=[WHITE, *palette], alpha=[0])


class BuildBallTest(unittest.TestCase):
    # Equivalence Class: an 18 by 18 ball in a 30 by 30 icon — centered in the 32 by 32 cell, the rest transparent
    def test_content_is_centered_in_the_cell(self):
        colored = {(x, y): 2 for x in range(6, 24) for y in range(6, 24)}
        colored[(6, 6)] = 1

        ball = sprite_shader.build_ball("poke-ball", icon_png(30, 30, colored, [RED, GREEN]))

        self.assertEqual(ball.box, (7, 24, 7, 24))
        self.assertEqual(len(ball.pixels), 1024)
        self.assertEqual(ball.pixels[7 * 32 + 7], 1)
        self.assertEqual({ball.pixels[y * 32 + x] for y in range(7, 25) for x in range(7, 25)}, {1, 2})
        self.assertEqual(sum(1 for index in ball.pixels if index), 18 * 18)

    # Equivalence Class: content 3 wide and 2 high — one pixel left of the middle, the rows around the middle
    def test_odd_content_sits_left_of_the_middle(self):
        colored = {(x, y): 1 for x in range(3) for y in range(2)}

        ball = sprite_shader.build_ball("dot", icon_png(8, 8, colored, [RED]))

        self.assertEqual(ball.box, (14, 16, 15, 16))

    # Equivalence Class: the same content at two places of two icon sizes — the same ball
    def test_place_in_the_icon_does_not_matter(self):
        near = icon_png(30, 30, {(0, 0): 1, (1, 1): 2}, [RED, GREEN])
        far = icon_png(32, 20, {(30, 18): 1, (31, 19): 2}, [RED, GREEN])

        self.assertEqual(sprite_shader.build_ball("dot", near), sprite_shader.build_ball("dot", far))

    # Equivalence Class: colors in another order than the palette of the file — indexes in the order of first use
    def test_palette_follows_the_first_use(self):
        ball = sprite_shader.build_ball("dot", icon_png(4, 4, {(0, 0): 2, (1, 0): 1, (2, 0): 2}, [RED, GREEN]))

        self.assertEqual(ball.palette, (GREEN, RED))
        self.assertEqual(ball.pixels[15 * 32 + 14:15 * 32 + 17], (1, 2, 1))

    # Equivalence Class: an icon with exactly 15 colors — every color stays
    def test_fifteen_colors_stay(self):
        palette = [(value, 0, 0) for value in range(15, 0, -1)]

        ball = sprite_shader.build_ball("dot", icon_png(15, 1, {(x, 0): x + 1 for x in range(15)}, palette))

        self.assertEqual(ball.palette, tuple(palette))
        self.assertEqual(ball.pixels[15 * 32 + 8:15 * 32 + 23], tuple(range(1, 16)))

    # Equivalence Class: a full-color icon with 32 colors — reduced to 15 colors, without an error
    def test_more_colors_are_reduced(self):
        rows = [[(value * 8, 0, 0, 255) for value in range(32)]]

        ball = sprite_shader.build_ball("lapoke-ball", make_png(32, 1, rows, color_type=6))

        self.assertEqual(len(ball.palette), 15)
        self.assertEqual(ball.box, (0, 31, 15, 15))

    # Equivalence Class: an icon without an opaque pixel — ShaderError that names the ball
    def test_icon_without_pixels_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "ghost-ball.*without pixels"):
            sprite_shader.build_ball("ghost-ball", icon_png(4, 4, {}, [RED]))

    # Equivalence Class: data that does not decode — ShaderError that names the ball and the reason
    def test_decode_failure_names_the_ball(self):
        with self.assertRaisesRegex(ShaderError, "poke-ball.*not a PNG file"):
            sprite_shader.build_ball("poke-ball", b"<html>404</html>")
        with self.assertRaisesRegex(ShaderError, "strange-ball.*unsupported icon size 33x33"):
            sprite_shader.build_ball("strange-ball", icon_png(33, 33, {(0, 0): 1}, [RED]))


BALL_PNG = icon_png(4, 4, {(1, 1): 1}, [RED])


class FetchBallTest(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cache"
        self.requested = []

    def downloader(self, files):
        def download(url):
            self.requested.append(url)
            return files.get(url)

        return download

    # Equivalence Class: an icon in the cache — returned without a download
    def test_cached_icon_needs_no_download(self):
        self.cache.mkdir()
        (self.cache / "poke-ball.png").write_bytes(b"cached")

        icon = sprite_shader.fetch_ball("poke-ball", self.cache, self.downloader({}), BALL_SOURCE)

        self.assertEqual(icon, b"cached")
        self.assertEqual(self.requested, [])

    # Equivalence Class: an icon that only the source has — downloaded from the pinned commit and saved in the cache
    def test_icon_comes_from_the_pinned_commit(self):
        files = {f"{ITEMS}/poke-ball.png": BALL_PNG}

        icon = sprite_shader.fetch_ball("poke-ball", self.cache, self.downloader(files), BALL_SOURCE)

        self.assertEqual(icon, BALL_PNG)
        self.assertEqual(self.requested, [f"{ITEMS}/poke-ball.png"])
        self.assertEqual((self.cache / "poke-ball.png").read_bytes(), BALL_PNG)

    # Equivalence Class: a source with two addresses, the icon at the second — tried in order, taken from the second
    def test_icon_comes_from_the_first_address_that_has_it(self):
        source = sprite_shader.Source("abc", ("https://one/{name}.png", "https://two/{name}.png"), "page", None)
        files = {"https://two/poke-ball.png": BALL_PNG}

        icon = sprite_shader.fetch_ball("poke-ball", self.cache, self.downloader(files), source)

        self.assertEqual(icon, BALL_PNG)
        self.assertEqual(self.requested, ["https://one/poke-ball.png", "https://two/poke-ball.png"])

    # Equivalence Class: a name that the source does not have — ShaderError with the name and the list of every name, nothing cached
    def test_unknown_ball_is_rejected(self):
        names = "api.github.com/repos/PokeAPI/sprites/git/trees/97d1af6e69e0ca7b988526c1722d4e7f63ab5790:sprites/items"

        with self.assertRaisesRegex(ShaderError, f"pokee-ball.*{names}"):
            sprite_shader.fetch_ball("pokee-ball", self.cache, self.downloader({}), BALL_SOURCE)

        self.assertFalse(self.cache.exists())

    # Equivalence Class: a download that is not a usable icon — ShaderError that names the ball, nothing cached
    def test_download_that_is_no_icon_is_not_cached(self):
        for damaged in (b"<html>404</html>", BALL_PNG[:40], icon_png(33, 33, {(0, 0): 1}, [RED])):
            with self.subTest(damaged=damaged[:16]):
                files = {f"{ITEMS}/poke-ball.png": damaged}

                with self.assertRaisesRegex(ShaderError, "poke-ball"):
                    sprite_shader.fetch_ball("poke-ball", self.cache, self.downloader(files), BALL_SOURCE)

                self.assertFalse((self.cache / "poke-ball.png").exists())

    # Equivalence Class: a download that fails — the error reaches the caller, nothing cached
    def test_download_failure_leaves_no_cache(self):
        def download(url):
            raise ShaderError("offline")

        with self.assertRaisesRegex(ShaderError, "offline"):
            sprite_shader.fetch_ball("poke-ball", self.cache, download, BALL_SOURCE)

        self.assertFalse(self.cache.exists())

    # Equivalence Class: XDG_CACHE_HOME set, or empty — the items of a theme and commit under it, or under ~/.cache
    def test_default_cache_follows_the_xdg_cache_home(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/xdg", "HOME": "/home/ash"}):
            self.assertEqual(
                sprite_shader.default_ball_cache_dir(THEME, "abc"), Path("/xdg/dotfiles/pokemon-items/abc")
            )
            self.assertEqual(
                sprite_shader.default_ball_cache_dir(OTHER, "abc"), Path("/xdg/dotfiles/miffy-items/abc")
            )
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "", "HOME": "/home/ash"}):
            self.assertEqual(
                sprite_shader.default_ball_cache_dir(THEME, "abc"), Path("/home/ash/.cache/dotfiles/pokemon-items/abc")
            )


TINY = sprite_shader.Species(
    side=8,
    walk=((1, 2, 3, 4, 5, 6, 7, 8) + (0,) * 56,),
    idle=((0,) * 64, (15,) + (0,) * 63),
    palette=(RED, GREEN, BLUE),
)
LARGE = sprite_shader.Species(side=16, walk=((0,) * 256,), idle=((0,) * 256,), palette=(WHITE,))
# Three directions with two walk frames each: frame n has the palette index n + 1 in its first pixel
TURNING = sprite_shader.Species(
    side=8,
    walk=tuple((index,) + (0,) * 63 for index in range(1, 7)),
    idle=((7,) + (0,) * 63,),
    palette=(RED, GREEN, BLUE, WHITE, (1, 1, 1), (2, 2, 2), (3, 3, 3)),
    directions=3,
)
SPECIES = {"tiny": TINY, "large": LARGE, "turning": TURNING}
SETTINGS = sprite_shader.Config(scale=2.0, opacity=0.5, speed=30.0, segment=12.5, contrast=4.5, generations=())
LINUX = sprite_shader.Platform(linear=True, y_down=False)
MACOS = sprite_shader.Platform(linear=False, y_down=True)
UNIFORMS = """#version 430 core
uniform vec3 iResolution;
uniform float iTime;
uniform vec3 iBackgroundColor;
uniform vec3 iForegroundColor;
uniform sampler2D iChannel0;
out vec4 color;
void mainImage(out vec4 fragColor, in vec2 fragCoord);
void main() { mainImage(color, gl_FragCoord.xy); }
"""


def render(walk, fly, platform=LINUX):
    return sprite_shader.render_shader(sprite_shader.Generation("kanto", walk, fly), SPECIES, SETTINGS, platform, THEME)


def constant(shader, name):
    return re.search(rf"^const \w+ {name} = ([^;]+);$", shader, re.M).group(1)


def array(shader, name):
    return re.search(rf"^const \w+ {name}\[[^\]]*\] = \w+\[[^\]]*\]\((.*?)\);$", shader, re.M | re.S).group(1)


def integers(shader, name):
    return [int(value) for value in re.findall(r"(?<![A-Za-z\d])-?\d+", array(shader, name))]


def quads(shader):
    return [
        [int(value, 16) for value in re.findall(r"0x([0-9A-Fa-f]+)u", quad)]
        for quad in re.findall(r"uvec4\(([^()]*)\)", array(shader, "PIX"))
    ]


def boxes(shader):
    return [
        tuple(int(value) for value in match)
        for match in re.findall(r"ivec4\((-?\d+), (-?\d+), (-?\d+), (-?\d+)\)", array(shader, "FRAME_BOX"))
    ]


PALETTE_INDEX = """uint paletteIndex(int species, int frame, int x, int y) {
    int stored = FIRST_FRAME[species] + frame;
    ivec4 box = FRAME_BOX[stored];
    if (x < box.x || x > box.y || y < box.z || y > box.w) return 0u;
    int pixel = FIRST_PIXEL[stored] + (y - box.z) * (box.y - box.x + 1) + x - box.x;
    int word = pixel >> 3;
    return (PIX[word >> 2][word & 3] >> uint((pixel & 7) * 4)) & 15u;
}
"""


def palette_index(shader):
    first_frames = integers(shader, "FIRST_FRAME")
    frame_boxes = boxes(shader)
    first_pixels = integers(shader, "FIRST_PIXEL")
    pixels = quads(shader)

    def lookup(species, frame, x, y):
        stored = first_frames[species] + frame
        left, right, top, bottom = frame_boxes[stored]
        if x < left or x > right or y < top or y > bottom:
            return 0
        pixel = first_pixels[stored] + (y - top) * (right - left + 1) + x - left
        word = pixel >> 3
        return pixels[word >> 2][word & 3] >> (pixel & 7) * 4 & 15

    return lookup


def drawing(side, left, top, rows):
    frame = [0] * (side * side)
    for y, row in enumerate(rows):
        for x, index in enumerate(row):
            frame[(top + y) * side + left + x] = index
    return tuple(frame)


def render_species(**species):
    return sprite_shader.render_shader(
        sprite_shader.Generation("kanto", tuple(species), ()), species, SETTINGS, LINUX, THEME
    )


def colors(shader):
    return [
        tuple(round(float(part) * 255) for part in match)
        for match in re.findall(r"vec3\(([\d.]+), ([\d.]+), ([\d.]+)\)", array(shader, "PAL"))
    ]


class RenderShaderTest(unittest.TestCase):
    # Equivalence Class: settings on Linux — the settings as constants, linear colors, Y axis up
    def test_settings_and_linux_platform_become_constants(self):
        shader = render(("tiny",), ())

        self.assertEqual(float(constant(shader, "SCALE")), 2.0)
        self.assertEqual(float(constant(shader, "OPACITY")), 0.5)
        self.assertEqual(float(constant(shader, "SPEED")), 30.0)
        self.assertEqual(float(constant(shader, "SEGMENT")), 12.5)
        self.assertEqual(float(constant(shader, "MIN_TEXT_CONTRAST")), 4.5)
        self.assertEqual(constant(shader, "LINEAR"), "true")
        self.assertEqual(constant(shader, "Y_DOWN"), "false")

    # Equivalence Class: macOS — native colors, Y axis down
    def test_macos_platform_becomes_constants(self):
        shader = render(("tiny",), (), MACOS)

        self.assertEqual(constant(shader, "LINEAR"), "false")
        self.assertEqual(constant(shader, "Y_DOWN"), "true")

    # Equivalence Class: a Pokémon listed more than once — one sprite for each entry, one set of pixels for each name
    def test_repeated_pokemon_share_their_pixels(self):
        shader = render(("tiny", "large", "tiny"), ("large",))

        self.assertEqual(constant(shader, "SPRITES"), "4")
        self.assertEqual(constant(shader, "SPECIES"), "2")
        self.assertEqual(integers(shader, "SPECIES_OF"), [0, 1, 0, 1])
        self.assertEqual(array(shader, "PIX"), array(render(("tiny", "large"), ()), "PIX"))
        self.assertEqual(constant(shader, "FRAMES"), "5")

    # Equivalence Class: walk and fly lists — the walkers come first and WALKERS counts them
    def test_walkers_come_before_flyers(self):
        self.assertEqual(constant(render(("tiny", "large", "tiny"), ("large",)), "WALKERS"), "3")
        self.assertEqual(constant(render((), ("tiny",)), "WALKERS"), "0")
        self.assertEqual(constant(render(("tiny",), ()), "WALKERS"), "1")

    # Equivalence Class: sprites of different sizes, the first with three frames — each has its side and the position of its first frame
    def test_each_species_has_its_side_and_first_frame(self):
        shader = render(("tiny", "large"), ())

        self.assertEqual(integers(shader, "SIDE"), [8, 16])
        self.assertEqual(integers(shader, "FIRST_FRAME"), [0, 3])

    # Equivalence Class: walk and idle frames — each species has the count of its walk frames and of its idle frames
    def test_each_species_has_its_frame_ranges(self):
        shader = render(("tiny", "large"), ())

        self.assertEqual(integers(shader, "WALK_FRAMES"), [1, 1])
        self.assertEqual(integers(shader, "IDLE_FRAMES"), [2, 1])

    # Equivalence Class: a species that turns next to one that does not — each has the count of its directions, and the count of the walk frames of one direction
    def test_each_species_has_its_directions(self):
        shader = render(("tiny", "turning"), ())

        self.assertEqual(integers(shader, "DIRECTIONS"), [1, 3])
        self.assertEqual(integers(shader, "WALK_FRAMES"), [1, 2])
        self.assertEqual(integers(shader, "IDLE_FRAMES"), [2, 1])

    # Equivalence Class: the pixels of a species that turns — the walk frames of each direction in turn, then the idle frames
    def test_walks_of_all_directions_come_before_the_idle_frames(self):
        shader = render(("turning",), ())
        lookup = palette_index(shader)

        self.assertEqual(constant(shader, "FRAMES"), "7")
        self.assertEqual([lookup(0, frame, 0, 0) for frame in range(7)], [1, 2, 3, 4, 5, 6, 7])

    # Equivalence Class: how a sprite turns — only a species with more than one direction, in 0.4 seconds, toward where it walks down the screen on either platform, and toward the viewer when it does not move
    def test_only_a_species_with_directions_turns_toward_its_walk(self):
        shader = render(("tiny", "turning"), ())
        lines = [line.strip() for line in shader.splitlines()]

        self.assertEqual(float(constant(shader, "TURN_SECONDS")), 0.4)
        self.assertIn("if (turns > 1) {", lines)
        self.assertIn("float down = Y_DOWN ? way.y : -way.y;", lines)
        self.assertIn("float heading = way == vec2(0.0) ? 0.0 : atan(abs(way.x), down);", lines)
        self.assertEqual(shader.count("const float PI = "), 1)

    # Equivalence Class: pixels — those of each frame, walk before idle, one after the other from the low bits, and zeros that fill the last element
    def test_pixels_are_packed_in_frame_order(self):
        self.assertEqual(quads(render(("tiny", "large"), ())), [[0x87654321, 0xF, 0, 0]])

    # Equivalence Class: two full frames of 64 pixels, sixteen words — an array of four elements with four words each
    def test_four_words_share_an_element(self):
        full = sprite_shader.Species(side=8, walk=((1,) * 64,), idle=((2,) * 64,), palette=(RED, GREEN))

        shader = render_species(full=full)

        self.assertIn("const uvec4 PIX[4] = uvec4[4](", shader)
        self.assertEqual(quads(shader), [[0x11111111] * 4] * 2 + [[0x22222222] * 4] * 2)

    # Equivalence Class: a frame with empty columns and rows around its sprite, and an empty pixel in it — the box from its first to its last column and row, and only the pixels in there
    def test_frame_is_stored_without_its_empty_border(self):
        frame = drawing(8, 2, 5, [(1, 2, 3), (4, 0, 6)])

        shader = render_species(small=sprite_shader.Species(side=8, walk=(frame,), idle=(frame,), palette=(RED,)))

        self.assertEqual(boxes(shader), [(2, 4, 5, 6), (2, 4, 5, 6)])
        self.assertEqual(quads(shader), [[0x604321, 0, 0, 0]])

    # Equivalence Class: the same two pictures in other places, in the frames of one sprite and of a larger one — the pixels of each picture once, and a box for each place
    def test_picture_in_several_places_is_stored_once(self):
        picture, dot = [(1, 2), (3, 4)], [(5,)]
        small_walk = (drawing(8, 0, 6, picture), drawing(8, 0, 5, picture))
        big_walk = (drawing(16, 9, 1, picture), drawing(16, 0, 0, picture))

        shader = render_species(
            small=sprite_shader.Species(side=8, walk=small_walk, idle=(drawing(8, 6, 0, dot),), palette=(RED,)),
            big=sprite_shader.Species(side=16, walk=big_walk, idle=(drawing(16, 3, 15, dot),), palette=(RED,)),
        )

        self.assertEqual(integers(shader, "FIRST_FRAME"), [0, 3])
        self.assertEqual(boxes(shader)[:3], [(0, 1, 6, 7), (0, 1, 5, 6), (6, 6, 0, 0)])
        self.assertEqual(boxes(shader)[3:], [(9, 10, 1, 2), (0, 1, 0, 1), (3, 3, 15, 15)])
        self.assertEqual(integers(shader, "FIRST_PIXEL"), [0, 0, 4, 0, 0, 4])
        self.assertEqual(quads(shader), [[0x54321, 0, 0, 0]])

    # Boundary Value: a sprite without a pixel in any frame — nothing anywhere, and an array of one element, because GLSL has no empty array
    def test_sprite_without_pixels_is_empty_everywhere(self):
        shader = render(("large",), ())
        lookup = palette_index(shader)

        self.assertEqual({lookup(0, frame, x, y) for frame in range(2) for y in range(16) for x in range(16)}, {0})
        self.assertIn("const uvec4 PIX[1] = uvec4[1](", shader)
        self.assertEqual(quads(shader), [[0, 0, 0, 0]])

    # Equivalence Class: every place of two species whose frames are full, have empty borders of each width, repeat, or are empty — the lookup of the shader finds the palette index that the sprite has there
    def test_lookup_finds_every_pixel(self):
        pick = random.Random(41)

        def full(side):
            return tuple(pick.choices(range(16), k=side * side))

        def bordered(side):
            left, top = pick.randrange(side), pick.randrange(side)
            width, height = pick.randint(1, side - left), pick.randint(1, side - top)
            return drawing(side, left, top, [pick.choices(range(16), k=width) for _ in range(height)])

        def frames(side):
            drawn = [full(side), *(bordered(side) for _ in range(20)), (0,) * side * side]
            return tuple(drawn + drawn[:3])

        species = {
            "small": sprite_shader.Species(side=8, walk=frames(8), idle=frames(8), palette=(RED,)),
            "big": sprite_shader.Species(side=16, walk=frames(16), idle=frames(16), palette=(RED,)),
        }

        shader = render_species(**species)

        self.assertIn(PALETTE_INDEX, shader)
        lookup = palette_index(shader)
        for number, entry in enumerate(species.values()):
            for frame, pixels in enumerate(entry.walk + entry.idle):
                with self.subTest(species=number, frame=frame):
                    cells = [(x, y) for y in range(entry.side) for x in range(entry.side)]
                    self.assertEqual([lookup(number, frame, x, y) for x, y in cells], list(pixels))

    # Equivalence Class: palettes — sixteen entries for each species, entry 0 unused, then the colors
    def test_each_species_has_sixteen_palette_entries(self):
        palette = colors(render(("tiny", "large"), ()))

        self.assertEqual(len(palette), 32)
        self.assertEqual(palette[1:4], [RED, GREEN, BLUE])
        self.assertEqual(palette[17], WHITE)

    # Equivalence Class: two species with the same frames and other palettes — one set of frames, and a palette for each
    def test_species_with_the_same_frames_share_them(self):
        recolored = sprite_shader.Species(side=8, walk=TINY.walk, idle=TINY.idle, palette=(WHITE, RED, BLUE))

        shader = sprite_shader.render_shader(
            sprite_shader.Generation("kanto", ("tiny", "recolored", "large"), ()),
            {**SPECIES, "recolored": recolored},
            SETTINGS,
            LINUX,
            THEME,
        )

        self.assertEqual(integers(shader, "FIRST_FRAME"), [0, 0, 3])
        self.assertEqual(constant(shader, "FRAMES"), "5")
        self.assertEqual(colors(shader)[1:4], [RED, GREEN, BLUE])
        self.assertEqual(colors(shader)[17:20], [WHITE, RED, BLUE])

    # Equivalence Class: the first line of a shader — the generator and the config file of its theme
    def test_shader_names_the_generator_of_its_theme(self):
        generation = sprite_shader.Generation("kanto", ("tiny",), ())

        self.assertEqual(
            render(("tiny",), ()).splitlines()[0],
            "// Generated by ghostty/pokemon_shader.py from ghostty/pokemon.toml. Do not edit.",
        )
        self.assertEqual(
            sprite_shader.render_shader(generation, SPECIES, SETTINGS, LINUX, OTHER).splitlines()[0],
            "// Generated by ghostty/miffy_shader.py from ghostty/miffy.toml. Do not edit.",
        )

    # Equivalence Class: a rendered shader with the uniforms of Ghostty — it compiles as GLSL 4.30
    @unittest.skipUnless(shutil.which("glslangValidator"), "glslangValidator is not installed")
    def test_shader_compiles(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for platform in (LINUX, MACOS):
            with self.subTest(platform=platform):
                source = directory / "pokemon.frag"
                source.write_text(UNIFORMS + render(("tiny", "large", "tiny"), ("large",), platform))

                result = subprocess.run(["glslangValidator", str(source)], capture_output=True, text=True)

                self.assertEqual(result.returncode, 0, result.stdout)

    # Equivalence Class: a sprite that rests after a walk to the left — walk and idle frames share one mirror condition, the direction of the last walk
    def test_resting_sprites_face_the_way_they_walked(self):
        shader = render(("tiny",), ("large",))
        mirrors = [line.strip() for line in shader.splitlines() if "side - 1 - x" in line]

        self.assertEqual(mirrors, ["if (to.x < from.x) x = side - 1 - x;"])


# A sprite with shadows: its second pixel is in shade, and its third pixel is its shadow on the ground
SHADOWED = sprite_shader.Species(
    side=8,
    walk=((1, 2, 3) + (0,) * 61,),
    idle=((1, 2, 3) + (0,) * 61,),
    palette=(RED, RED, None),
    shaded=(RED, GREEN, BLUE),
)


def render_shadowed(walk, platform=LINUX):
    return sprite_shader.render_shader(
        sprite_shader.Generation("kanto", walk, ()), {**SPECIES, "shadowed": SHADOWED}, SETTINGS, platform, THEME
    )


def palette_colors(shader, name):
    return [
        None if match[0].startswith("-") else tuple(round(float(part) * 255) for part in match)
        for match in re.findall(r"vec3\((-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\)", array(shader, name))
    ]


class ShadowsShaderTest(unittest.TestCase):
    # Equivalence Class: generations with no sprite that has shadows, with and without balls — one palette, which each pixel takes on every theme
    def test_generation_without_shadows_has_one_palette(self):
        shaders = {
            "linux": render(("tiny", "large", "turning"), ("large",), LINUX),
            "macos": render(("tiny", "large", "turning"), ("large",), MACOS),
            "balls": render_balls(),
        }

        for name, shader in shaders.items():
            with self.subTest(shader=name):
                self.assertNotIn("SHADED", shader)
                self.assertNotIn("lightTheme", shader)
                self.assertIn("mix(shown, PAL[species * 16 + int(index)], OPACITY * onBackground)", shader)

    # Equivalence Class: a generation whose sprites have pictures with shadows that are their flat pictures — the shader of a generation without shadows
    def test_shadows_that_change_no_color_add_nothing(self):
        same = dataclasses.replace(TINY, shaded=TINY.palette)

        shader = sprite_shader.render_shader(
            sprite_shader.Generation("kanto", ("tiny", "large"), ()), {**SPECIES, "tiny": same}, SETTINGS, LINUX, THEME
        )

        self.assertEqual(shader, render(("tiny", "large"), ()))

    # Equivalence Class: a generation with a sprite that has shadows — a second palette of sixteen entries a species, with the colors of the pictures with shadows
    def test_shadows_get_a_second_palette(self):
        shader = render_shadowed(("shadowed", "tiny"))

        self.assertEqual(len(palette_colors(shader, "SHADED")), 32)
        self.assertEqual(palette_colors(shader, "SHADED")[1:4], [RED, GREEN, BLUE])
        self.assertEqual(len(palette_colors(shader, "PAL")), 32)

    # Equivalence Class: an index that the flat pictures have no pixel for — a negative color in the flat palette, and the shader draws no pixel for a negative color
    def test_pixel_of_one_palette_only_is_negative_in_the_other(self):
        shader = render_shadowed(("shadowed",))

        self.assertEqual(palette_colors(shader, "PAL")[1:4], [RED, RED, None])
        self.assertIn("vec3(-1.0000, -1.0000, -1.0000)", array(shader, "PAL"))
        self.assertIn("if (color.r < 0.0) continue;", shader)

    # Equivalence Class: a species without shadows next to one with them — the same colors in both palettes, so it looks the same on every theme
    def test_species_without_shadows_has_the_same_colors_in_both_palettes(self):
        shader = render_shadowed(("shadowed", "tiny"))

        self.assertEqual(palette_colors(shader, "SHADED")[17:20], [RED, GREEN, BLUE])
        self.assertEqual(palette_colors(shader, "SHADED")[16:], palette_colors(shader, "PAL")[16:])

    # Equivalence Class: the frames of a sprite with shadows — the frames and the pixels that the same sprite has without a second palette
    def test_shadows_add_no_pixels(self):
        plain = dataclasses.replace(SHADOWED, palette=(RED, RED, RED), shaded=None)
        without = sprite_shader.render_shader(
            sprite_shader.Generation("kanto", ("shadowed", "tiny"), ()), {**SPECIES, "shadowed": plain}, SETTINGS, LINUX, THEME
        )

        shader = render_shadowed(("shadowed", "tiny"))

        for name in ("FIRST_FRAME", "FRAME_BOX", "FIRST_PIXEL", "PIX"):
            with self.subTest(array=name):
                self.assertEqual(array(shader, name), array(without, name))

    # Equivalence Class: which palette a pixel takes — the one with shadows on a light theme, and a light theme is one whose text keepTextReadable leaves as it is
    def test_light_theme_takes_the_palette_with_shadows(self):
        shader = render_shadowed(("shadowed",))
        same_test = "luminance(toLinear(iForegroundColor)) <= luminance(toLinear(iBackgroundColor))"

        self.assertIn(f"bool lightTheme() {{\n    return {same_test};\n}}", shader)
        self.assertIn("float text = luminance(toLinear(iForegroundColor));", shader)
        self.assertIn("if (text <= luminance(toLinear(iBackgroundColor))) return linearColor;", shader)
        self.assertIn(
            "vec3 color = lightTheme() ? SHADED[species * 16 + int(index)] : PAL[species * 16 + int(index)];", shader
        )
        self.assertIn("mix(shown, color, OPACITY * onBackground)", shader)
        self.assertNotIn("mix(shown, PAL[", shader)

    # Equivalence Class: a rendered shader with shadows and the uniforms of Ghostty — it compiles as GLSL 4.30
    @unittest.skipUnless(shutil.which("glslangValidator"), "glslangValidator is not installed")
    def test_shader_with_shadows_compiles(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for platform in (LINUX, MACOS):
            with self.subTest(platform=platform):
                source = directory / "miffy3d.frag"
                source.write_text(UNIFORMS + render_shadowed(("shadowed", "tiny", "turning"), platform))

                result = subprocess.run(["glslangValidator", str(source)], capture_output=True, text=True)

                self.assertEqual(result.returncode, 0, result.stdout)


def floats(text):
    return [float(value) for value in re.findall(r"(?<![A-Za-z\d.])-?\d+\.\d+", text)]


def ball_words(shader):
    return [int(value, 16) for value in re.findall(r"0x([0-9A-Fa-f]+)u", array(shader, "BALL_PIX"))]


def ball_colors(shader):
    return [
        tuple(round(float(part) * 255) for part in match)
        for match in re.findall(r"vec3\(([\d.]+), ([\d.]+), ([\d.]+)\)", array(shader, "BALL_PAL"))
    ]


def ball(box, rows, palette):
    left, _, top, _ = box
    pixels = [0] * (32 * 32)
    for y, row in enumerate(rows):
        for x, index in enumerate(row):
            pixels[(top + y) * 32 + left + x] = index
    return sprite_shader.Ball(tuple(pixels), tuple(palette), box)


DOT = ball((15, 16, 15, 16), [(1, 1), (1, 1)], [RED])
BAR = ball((14, 17, 15, 16), [(1, 2, 1, 2), (2, 1, 2, 1)], [GREEN, BLUE])
BALL_KINDS = {"dot": DOT, "bar": BAR}


def render_balls(
    names=("dot", "bar"),
    walk=("tiny",),
    fly=(),
    platform=LINUX,
    generation="kanto",
    kinds=BALL_KINDS,
    species=SPECIES,
    **settings,
):
    config = dataclasses.replace(SETTINGS, balls=tuple(names), **settings)
    return sprite_shader.render_shader(
        sprite_shader.Generation(generation, walk, fly), species, config, platform, THEME, kinds
    )


def wobbling_kind(order, place, kicked, changes):
    left = len(order) - len(kicked)
    if left < 1:
        return kicked[0]
    position = changes % left
    for taken in sorted(place[kind] for kind in kicked):
        if position >= taken:
            position += 1
    return order[position]


def second_kicked_kind(first, other):
    return other + 1 if other >= first else other


KICKED_KIND = """int kickedKind(int scene, int kicker) {
    int first = int(pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0x51u) % uint(BALLS));
    if (kicker == 0 || BALLS < 2) return first;
    int other = int(pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0xA7u) % uint(max(BALLS - 1, 1)));
    return other >= first ? other + 1 : other;
}
"""

WOBBLING_KIND = """int wobblingKind(int changes) {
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
"""


def species_with_idle_box_2_5_3_6():
    first = [0] * 64
    first[3 * 8 + 2] = 1
    second = [0] * 64
    second[6 * 8 + 5] = 1
    return sprite_shader.Species(side=8, walk=((1,) * 64,), idle=(tuple(first), tuple(second)), palette=(RED,))


class RenderBallsTest(unittest.TestCase):
    # Equivalence Class: a config without balls — no ball constant, array, or function in the shader
    def test_shader_without_balls_has_no_ball_code(self):
        shader = render(("tiny",), ())

        for word in ("BALL", "WOBBLE", "CHASE", "SCENE", "BLOCK"):
            with self.subTest(word=word):
                self.assertNotIn(word, shader)

    # Equivalence Class: a shader with balls — pi once, for the balls and for the turns
    def test_shader_with_balls_has_pi_once(self):
        self.assertEqual(render_balls().count("const float PI = "), 1)

    # Equivalence Class: two balls with the default ball settings — the count, the settings, and the values derived from them
    def test_ball_settings_become_constants(self):
        shader = render_balls()

        self.assertEqual(constant(shader, "BALLS"), "2")
        self.assertEqual(float(constant(shader, "WOBBLE")), 11.0)
        self.assertEqual(float(constant(shader, "CHASE")), 9.0)
        self.assertEqual(constant(shader, "SCENE_CHANGES"), "27")
        self.assertEqual(float(constant(shader, "CHASE_START")), 18.0)

    # Equivalence Class: a swap of 0.45, 2.25, 2.5, and 2.75 wobbles — a scene of 1, 2, 3, and 3 changes
    def test_scene_is_a_whole_number_of_changes(self):
        for swap, changes in ((5.0, "1"), (9.0, "2"), (10.0, "3"), (11.0, "3")):
            with self.subTest(swap=swap):
                wobble = 11.0 if swap == 5.0 else 4.0

                self.assertEqual(constant(render_balls(wobble=wobble, swap=swap), "SCENE_CHANGES"), changes)

    # Equivalence Class: another chase setting — the chase clock starts two chase segments ahead
    def test_chase_starts_two_segments_ahead(self):
        self.assertEqual(float(constant(render_balls(chase=2.5), "CHASE_START")), 5.0)

    # Equivalence Class: two generation names — the CRC-32 of each name as the seed, and a wobble start below one wobble
    def test_seed_comes_from_the_generation_name(self):
        kanto = render_balls()
        johto = render_balls(generation="johto")

        self.assertEqual(constant(kanto, "BALL_SEED"), "2135754550u")
        self.assertEqual(constant(johto, "BALL_SEED"), "2793350407u")
        self.assertAlmostEqual(float(constant(kanto, "WOBBLE_START")), 6.05)
        self.assertAlmostEqual(float(constant(johto, "WOBBLE_START")), 4.477)

    # Equivalence Class: balls with different content boxes — the union as the shared box, and each box in list order
    def test_shared_box_is_the_union_of_the_boxes(self):
        shader = render_balls()

        self.assertEqual(floats(constant(shader, "SHARED_BOX")), [14.0, 17.0, 15.0, 16.0])
        self.assertEqual(
            [constant(shader, name) for name in ("BLOCK_LEFT", "BLOCK_TOP", "BLOCK_WIDTH", "BLOCK_HEIGHT")],
            ["14", "15", "4", "2"],
        )
        self.assertEqual(floats(array(shader, "BALL_BOX")), [15.0, 16.0, 15.0, 16.0, 14.0, 17.0, 15.0, 16.0])

    # Equivalence Class: the pixels of each ball inside the shared box — packed row by row, one word for eight pixels
    def test_ball_pixels_are_packed_inside_the_shared_box(self):
        shader = render_balls()

        self.assertEqual(constant(shader, "BALL_WORDS"), "1")
        self.assertEqual(ball_words(shader), [0x01100110, 0x12122121])

    # Equivalence Class: a shared box of nine pixels — two words for each ball, the ninth pixel in the low bits of the second
    def test_block_that_does_not_fill_a_word_is_padded(self):
        square = ball((14, 16, 14, 16), [(1, 0, 0), (0, 0, 0), (0, 0, 2)], [RED, GREEN])

        shader = render_balls(names=("square", "other"), kinds={"square": square, "other": square})

        self.assertEqual(constant(shader, "BALL_WORDS"), "2")
        self.assertEqual(ball_words(shader), [0x1, 0x2, 0x1, 0x2])

    # Equivalence Class: ball palettes — sixteen entries for each ball, entry 0 unused, then the colors
    def test_each_ball_has_sixteen_palette_entries(self):
        palette = ball_colors(render_balls())

        self.assertEqual(len(palette), 32)
        self.assertEqual(palette[1], RED)
        self.assertEqual(palette[17:19], [GREEN, BLUE])

    # Equivalence Class: a table of one sprite, and tables of two and three sprites in walk, in fly, and in both — one kicker, then two
    def test_kickers_are_the_first_two_sprites(self):
        self.assertEqual(constant(render_balls(walk=("tiny",)), "KICKERS"), "1")
        tables = (
            (("tiny", "large"), ()),
            (("tiny", "large"), ("large",)),
            (("tiny",), ("large",)),
            ((), ("tiny", "large")),
            (("tiny", "tiny"), ()),
        )
        for walk, fly in tables:
            with self.subTest(walk=walk, fly=fly):
                self.assertEqual(constant(render_balls(walk=walk, fly=fly), "KICKERS"), "2")

    # Equivalence Class: two kickers of different species, and one species twice — the idle box of each kicker, in sprite order
    def test_each_kicker_has_its_idle_box(self):
        walker = species_with_idle_box_2_5_3_6()

        shader = render_balls(walk=("walker", "large"), species={"walker": walker, "large": LARGE})

        self.assertEqual(floats(array(shader, "CHASER_BOX")), [2.0, 5.0, 3.0, 6.0, 0.0, 15.0, 0.0, 15.0])
        self.assertEqual(floats(array(render_balls(walk=("tiny", "tiny")), "CHASER_BOX")), [0.0] * 8)

    # Equivalence Class: a table of one sprite — one box in the array of kicker boxes
    def test_single_kicker_has_one_box(self):
        self.assertEqual(floats(array(render_balls(walk=("large",)), "CHASER_BOX")), [0.0, 15.0, 0.0, 15.0])

    # Equivalence Class: idle frames with pixels at different places, a walk frame that is full — the box around the idle pixels
    def test_chaser_box_covers_every_idle_frame(self):
        walker = species_with_idle_box_2_5_3_6()

        shader = render_balls(walk=("walker", "tiny"), species={"walker": walker, "tiny": TINY})

        self.assertEqual(sprite_shader.idle_box(walker), (2, 5, 3, 6))
        self.assertEqual(floats(array(shader, "CHASER_BOX"))[:4], [2.0, 5.0, 3.0, 6.0])

    # Equivalence Class: no walker, so the first flyer chases — the idle box of that flyer
    def test_first_flyer_chases_without_a_walker(self):
        self.assertEqual(floats(array(render_balls(walk=(), fly=("tiny", "large")), "CHASER_BOX"))[:4], [0.0] * 4)

    # Equivalence Class: a first sprite whose idle frames are transparent — the whole canvas as its box
    def test_chaser_without_idle_pixels_takes_the_whole_canvas(self):
        self.assertEqual(sprite_shader.idle_box(LARGE), (0, 15, 0, 15))
        self.assertEqual(
            floats(array(render_balls(walk=("large", "tiny")), "CHASER_BOX"))[:4], [0.0, 15.0, 0.0, 15.0]
        )

    # Equivalence Class: four balls in two generations — another order for each generation, and its inverse
    def test_ball_order_follows_the_generation(self):
        names = ("a", "b", "c", "d")
        kinds = {name: DOT for name in names}

        kanto = render_balls(names=names, kinds=kinds)
        johto = render_balls(names=names, kinds=kinds, generation="johto")

        self.assertEqual(sprite_shader.ball_order("kanto", names), [3, 2, 0, 1])
        self.assertEqual((integers(kanto, "BALL_ORDER"), integers(kanto, "BALL_PLACE")), ([3, 2, 0, 1], [2, 3, 1, 0]))
        self.assertEqual((integers(johto, "BALL_ORDER"), integers(johto, "BALL_PLACE")), ([1, 2, 3, 0], [3, 0, 1, 2]))

    # Equivalence Class: 1, 2, 3, 4, and 38 balls with one and with two kickers, every choice of kicked kinds — the balls differ, and the wobbling ball shows each kind that is left once before it repeats; with no kind left it is the first kicked kind
    def test_wobbling_ball_takes_turns_through_the_other_kinds(self):
        for count in (1, 2, 3, 4, 38):
            names = tuple(f"ball-{index}" for index in range(count))
            shader = render_balls(names=names, kinds={name: DOT for name in names})
            order = integers(shader, "BALL_ORDER")
            place = integers(shader, "BALL_PLACE")
            self.assertEqual(sorted(order), list(range(count)))
            self.assertEqual([order[position] for position in place], list(range(count)))
            one_kicker = [(first,) for first in range(count)]
            two_kickers = [
                (first, second_kicked_kind(first, other)) for first in range(count) for other in range(count - 1)
            ] or [(0, 0)]
            for kicked in one_kicker + two_kickers:
                left = count - len(kicked)
                kinds = [wobbling_kind(order, place, kicked, changes) for changes in range(3 * count)]
                with self.subTest(count=count, kicked=kicked):
                    if left < 1:
                        self.assertEqual(set(kinds), {kicked[0]})
                        continue
                    self.assertEqual(len(set(kicked)), len(kicked))
                    self.assertFalse(set(kinds) & set(kicked))
                    for start in range(2 * count):
                        self.assertEqual(len(set(kinds[start:start + left])), left)

    # Equivalence Class: one kind of ball and two kickers — no remainder by BALLS - 1, which is 0 there, not even in the branch that never runs
    def test_one_kind_takes_no_remainder_by_zero(self):
        shader = render_balls(names=("dot",), walk=("tiny", "large"))

        self.assertEqual((constant(shader, "BALLS"), constant(shader, "KICKERS")), ("1", "2"))
        self.assertNotIn("% uint(BALLS - 1)", shader)
        self.assertIn("% uint(max(BALLS - 1, 1))", shader)

    # Equivalence Class: the kind functions of a shader with balls, with one and with two kickers — the exact text that wobbling_kind and second_kicked_kind model: one kind for every kicker below two kinds, the second kicked kind skips the first, and the wobbling ball skips every kicked kind
    def test_kinds_follow_the_model(self):
        for walk in (("tiny",), ("tiny", "large")):
            shader = render_balls(walk=walk)
            with self.subTest(walk=walk):
                self.assertIn(KICKED_KIND, shader)
                self.assertIn(WOBBLING_KIND, shader)

    # Equivalence Class: the places of the balls — the longer side in one part for each ball, the wobbling ball in the first part and each kicker in the next, a rim at the ends of the pane and a gap at the borders between parts, and no negative room
    def test_each_ball_has_a_part_of_the_longer_side(self):
        shader = render_balls()

        for line in (
            "float size = along / float(KICKERS + 1);",
            "float gap = min(cell * PART_GAP, size * PART_GAP_SHARE);",
            "float rim = min(cell * RIM, size * RIM_SHARE);",
            "int place = (wide || !Y_DOWN) ? part : KICKERS - part;",
            "float start = float(place) * size + (place == 0 ? rim : gap);",
            "float end = float(place + 1) * size - (place == KICKERS ? rim : gap);",
            "float a = start + unit.x * max(end - start, 0.0);",
            "return ballSpot(0, pcgHash(uint(scene) * 0x9E3779B9u + BALL_SEED + 0x1F3Du));",
            "return ballSpot(kicker + 1, pcgHash(index * 0x27D4EB2Fu + BALL_SEED + 0x165667B1u + uint(kicker) * 0x9E3779B1u));",
        ):
            with self.subTest(line=line):
                self.assertIn(line, shader)

    # Equivalence Class: macOS with balls — native colors, Y axis down, and the same ball data
    def test_macos_platform_keeps_the_ball_data(self):
        shader = render_balls(platform=MACOS)

        self.assertEqual((constant(shader, "LINEAR"), constant(shader, "Y_DOWN")), ("false", "true"))
        self.assertEqual(ball_words(shader), [0x01100110, 0x12122121])

    # Equivalence Class: a shader with balls — the wobbling ball and one ball for each kicker are drawn before the sprites, and each kicker follows its own chase
    def test_every_ball_is_drawn_and_each_kicker_chases(self):
        shader = render_balls()
        body = shader[shader.index("void mainImage"):]

        self.assertIn("for (int ball = 0; ball <= KICKERS; ball++) {", body)
        self.assertLess(body.index("ballTexel(ball, fragCoord)"), body.index("for (int sprite = 0;"))
        self.assertEqual(body.count("if (sprite < KICKERS) {"), 2)
        self.assertIn("legs = chaseLegs(sprite);", body)
        self.assertIn("from = chaseSeat(uint(leg), range, sprite);", body)
        self.assertIn("to = chaseSeat(uint(leg) + 1u, range, sprite);", body)

    # Equivalence Class: a roll that would take longer than the time to the next kick of the same kicker — each roll ends by that kick
    def test_roll_is_limited_by_the_next_kick(self):
        shader = render_balls()

        self.assertIn("min(max(span / (SPEED * SCALE * ROLL_SPEED_FACTOR), SHORTEST_ROLL), untilNextKick)", shader)
        self.assertIn(
            "rollFrom(leg + 1u, iTime - kicked, kickTime(leg + 1u, range, kicker) - kicked, kicker)", shader
        )
        self.assertIn("rollFrom(leg, iTime - before, kicked - before, kicker)", shader)

    # Equivalence Class: the chase of a kicker — the phase of its own sprite number, the speed of a walker or a flyer, its own idle box for the reach, the centre, and the feet of its seat, its own sprite size, and nothing fixed to the first sprite
    def test_each_kicker_has_its_own_phase_speed_and_seat(self):
        shader = render_balls()

        self.assertEqual(shader.count("random(uint(kicker) * 17u + 3u)"), 2)
        self.assertIn("float speed = SPEED * SCALE * (kicker < WALKERS ? 1.0 : FLY_SPEED_FACTOR);", shader)
        self.assertIn("vec4 body = CHASER_BOX[kicker];", shader)
        self.assertIn("float reach = (SHARED_BOX.y - SHARED_BOX.x + body.y - body.x) * 0.5 + 1.0 + SEAT_GAP;", shader)
        self.assertIn("float bodyCentre = (body.x + body.y + 1.0) * 0.5 * SCALE;", shader)
        self.assertIn("float bodyFloor = side - 1.0 - body.w;", shader)
        self.assertEqual(shader.count("float(SIDE[SPECIES_OF[kicker]])"), 2)
        self.assertIn("vec2 spot = kickSpot(index, kicker);", shader)
        self.assertIn("vec2 end = kickSpot(index + 1u, kicker);", shader)
        for fixed in ("CHASER_BOX[0]", "random(3u)", "SPECIES_OF[0]", "kickSpot(index, 0)", "kickSpot(index + 1u, 0)"):
            with self.subTest(fixed=fixed):
                self.assertNotIn(fixed, shader)

    # Equivalence Class: a pixel outside the cell of a ball — ballTexel returns before it looks up the kind, the box, and the pivot of that ball
    def test_ball_kind_is_looked_up_only_inside_the_cell(self):
        shader = render_balls()
        body = shader[shader.index("vec4 ballTexel(int ball, vec2 fragCoord) {"):]
        body = body[:body.index("\n}\n")]
        outside = body.index("local.x >= BALL_CELL || local.y >= BALL_CELL) return vec4(0.0);")

        for line in ("int kind = ", "vec4 box = BALL_BOX[kind];", "vec2 pivot = "):
            with self.subTest(line=line):
                self.assertGreater(body.index(line), outside)

    # Equivalence Class: the ball numbers of the draw loop — ball 0 wobbles, and ball k has the kind and the roll of the sprite k - 1
    def test_a_kicked_ball_takes_the_kind_of_its_kicker(self):
        shader = render_balls()

        self.assertIn("vec4 ballTexel(int ball, vec2 fragCoord) {", shader)
        self.assertIn("bool kicked = ball > 0;", shader)
        self.assertIn("int kind = kicked ? kickedKind(scene, ball - 1) : wobblingKind(changes);", shader)
        self.assertIn("vec3 state = kicked ? kickedBall(ball - 1) : vec3(wobblingSpot(scene), wobbleAngle());", shader)

    # Equivalence Class: 1 to 4 balls; one walker, two walkers and a flyer, a walker and a flyer, two flyers; both platforms — the shader compiles as GLSL 4.30
    @unittest.skipUnless(shutil.which("glslangValidator"), "glslangValidator is not installed")
    def test_shader_with_balls_compiles(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        names = ("dot", "bar", "third", "fourth")
        kinds = {**BALL_KINDS, "third": DOT, "fourth": BAR}
        tables = (
            (("tiny",), ()),
            (("tiny", "large"), ("large",)),
            (("tiny",), ("large",)),
            ((), ("tiny", "large")),
        )
        for count in (1, 2, 3, 4):
            for walk, fly in tables:
                for platform in (LINUX, MACOS):
                    with self.subTest(count=count, walk=walk, platform=platform):
                        source = directory / "pokemon.frag"
                        source.write_text(UNIFORMS + render_balls(names[:count], walk, fly, platform, kinds=kinds))

                        result = subprocess.run(["glslangValidator", str(source)], capture_output=True, text=True)

                        self.assertEqual(result.returncode, 0, result.stdout)
                        self.assertIn("ballTexel(", source.read_text())


class WriteShadersTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "shaders"

    # Equivalence Class: an output directory that does not exist — created with one file for each generation
    def test_each_generation_gets_a_file(self):
        sprite_shader.write_shaders({"gen1": "one", "gen2": "two"}, self.out, THEME)

        self.assertEqual((self.out / "pokemon-gen1.glsl").read_text(), "one")
        self.assertEqual((self.out / "pokemon-gen2.glsl").read_text(), "two")

    # Equivalence Class: a generation that already has a file — the file has the new text
    def test_existing_file_is_replaced(self):
        sprite_shader.write_shaders({"gen1": "old"}, self.out, THEME)

        sprite_shader.write_shaders({"gen1": "new"}, self.out, THEME)

        self.assertEqual((self.out / "pokemon-gen1.glsl").read_text(), "new")

    # Equivalence Class: no pokemon.glsl yet — a link to the first generation of the config
    def test_new_link_points_at_the_first_generation(self):
        sprite_shader.write_shaders({"gen2": "two", "gen1": "one"}, self.out, THEME)

        self.assertTrue((self.out / "pokemon.glsl").is_symlink())
        self.assertEqual((self.out / "pokemon.glsl").read_text(), "two")

    # Equivalence Class: a link to a generation that stays in the config — the link keeps its target
    def test_link_to_a_remaining_generation_stays(self):
        sprite_shader.write_shaders({"gen1": "one", "gen2": "two"}, self.out, THEME)
        (self.out / "pokemon.glsl").unlink()
        (self.out / "pokemon.glsl").symlink_to(self.out / "pokemon-gen2.glsl")

        sprite_shader.write_shaders({"gen1": "one", "gen2": "two"}, self.out, THEME)

        self.assertEqual((self.out / "pokemon.glsl").read_text(), "two")

    # Equivalence Class: a generation that left the config — its file is removed, files of other names stay
    def test_file_of_a_removed_generation_is_deleted(self):
        sprite_shader.write_shaders({"old": "old", "gen1": "one"}, self.out, THEME)
        (self.out / "cursor.glsl").write_text("cursor")
        (self.out / "notes.txt").write_text("notes")

        sprite_shader.write_shaders({"gen1": "one"}, self.out, THEME)

        self.assertFalse((self.out / "pokemon-old.glsl").exists())
        self.assertEqual((self.out / "cursor.glsl").read_text(), "cursor")
        self.assertEqual((self.out / "notes.txt").read_text(), "notes")

    # Equivalence Class: a link to a generation that left the config — it points at the first generation
    def test_link_to_a_removed_generation_moves(self):
        sprite_shader.write_shaders({"old": "old", "gen1": "one"}, self.out, THEME)

        sprite_shader.write_shaders({"gen1": "one"}, self.out, THEME)

        self.assertEqual((self.out / "pokemon.glsl").read_text(), "one")

    # Equivalence Class: two themes in one directory — each removes and links its own files only
    def test_themes_share_a_directory(self):
        sprite_shader.write_shaders({"gen1": "one"}, self.out, THEME)
        sprite_shader.write_shaders({"home": "two"}, self.out, OTHER)

        sprite_shader.write_shaders({"gen2": "three"}, self.out, THEME)

        self.assertFalse((self.out / "pokemon-gen1.glsl").exists())
        self.assertEqual((self.out / "miffy-home.glsl").read_text(), "two")
        self.assertEqual((self.out / "miffy.glsl").read_text(), "two")
        self.assertEqual((self.out / "pokemon.glsl").read_text(), "three")


class DefaultCacheDirTest(unittest.TestCase):
    # Equivalence Class: XDG_CACHE_HOME is set — the cache of a theme and commit is under it
    def test_cache_is_under_the_xdg_cache_home(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/x"}):
            self.assertEqual(sprite_shader.default_cache_dir(THEME, "abc"), Path("/x/dotfiles/pokemon-sprites/abc"))
            self.assertEqual(sprite_shader.default_cache_dir(OTHER, "abc"), Path("/x/dotfiles/miffy-sprites/abc"))

    # Equivalence Class: no XDG_CACHE_HOME — the cache is under ~/.cache
    def test_cache_falls_back_to_the_home_directory(self):
        environment = {key: value for key, value in os.environ.items() if key != "XDG_CACHE_HOME"}
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(
                sprite_shader.default_cache_dir(OTHER, "abc"),
                Path.home() / ".cache" / "dotfiles" / "miffy-sprites" / "abc",
            )


class MainTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = directory / "pokemon.toml"
        self.out = directory / "shaders"
        self.cache = directory / "cache"
        self.ball_cache = directory / "balls"
        self.files = {
            source_url("gen1", "pikachu", "walk"): sprite_gif(8, {0: 1}, [RED]),
            source_url("gen1", "pikachu", "idle"): sprite_gif(8, {1: 1}, [RED]),
            source_url("gen1", "zubat", "walk"): sprite_gif(16, {0: 1}, [BLUE]),
            source_url("gen1", "zubat", "idle"): sprite_gif(16, {1: 1}, [BLUE]),
        }

    def run_main(self, config, shown_config=None, download=None):
        self.config.write_text(config, encoding="utf-8")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = sprite_shader.main(
                [
                    "--config", str(self.config),
                    "--out-dir", str(self.out),
                    "--cache-dir", str(self.cache),
                    "--ball-cache-dir", str(self.ball_cache),
                ],
                THEME,
                download=download or self.files.get,
                shown_config=lambda: shown_config,
            )
        return code, stderr.getvalue()

    def add_balls(self):
        self.files[f"{ITEMS}/poke-ball.png"] = BALL_PNG
        self.files[f"{ITEMS}/master-ball.png"] = icon_png(6, 6, {(1, 1): 1, (2, 1): 2}, [GREEN, BLUE])
        return 'balls = ["poke-ball", "master-ball"]\n[kanto]\nwalk = ["pikachu"]\n\n[johto]\nfly = ["zubat"]\n'

    # Equivalence Class: two balls that the source has — exit 0, both balls in every shader, the icons in the ball cache
    def test_balls_reach_every_shader(self):
        code, _ = self.run_main(self.add_balls())

        self.assertEqual(code, 0)
        for name in ("kanto", "johto"):
            with self.subTest(generation=name):
                shader = (self.out / f"pokemon-{name}.glsl").read_text()
                self.assertEqual(constant(shader, "BALLS"), "2")
                self.assertEqual(ball_colors(shader)[1], RED)
                self.assertEqual(ball_colors(shader)[17:19], [GREEN, BLUE])
        self.assertEqual(sorted(path.name for path in self.ball_cache.iterdir()), ["master-ball.png", "poke-ball.png"])

    # Equivalence Class: downloaded icons — a later run needs no download
    def test_second_run_uses_the_ball_cache(self):
        config = self.add_balls()
        self.run_main(config)
        self.files.clear()

        code, _ = self.run_main(config)

        self.assertEqual(code, 0)

    # Equivalence Class: a config without balls — no request to the item source, and no ball in the shader
    def test_config_without_balls_asks_for_no_icon(self):
        requested = []

        def download(url):
            requested.append(url)
            return self.files.get(url)

        code, _ = self.run_main('[kanto]\nwalk = ["pikachu"]\n', download=download)

        self.assertEqual(code, 0)
        self.assertEqual([url for url in requested if "sprites/items" in url], [])
        self.assertNotIn("BALL", (self.out / "pokemon-kanto.glsl").read_text())

    # Equivalence Class: a ball that the source does not have — exit 1, its name and the list of every name on stderr, nothing written
    def test_unknown_ball_fails_without_output(self):
        self.add_balls()

        code, stderr = self.run_main('balls = ["poke-ball", "pokee-ball"]\n[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 1)
        self.assertIn("pokee-ball", stderr)
        self.assertIn("git/trees/97d1af6e69e0ca7b988526c1722d4e7f63ab5790:sprites/items", stderr)
        self.assertFalse(self.out.exists())

    # Equivalence Class: an unknown ball after an earlier run — exit 1 and the earlier shaders stay as they were
    def test_unknown_ball_keeps_the_earlier_shaders(self):
        self.run_main(self.add_balls())
        earlier = (self.out / "pokemon-kanto.glsl").read_text()

        code, _ = self.run_main('balls = ["poke-ball", "pokee-ball"]\n[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 1)
        self.assertEqual((self.out / "pokemon-kanto.glsl").read_text(), earlier)

    # Equivalence Class: no network for the icons after an earlier run without balls — exit 1, the reason on stderr, the earlier shaders stay
    def test_ball_download_error_keeps_the_earlier_shaders(self):
        self.run_main('[kanto]\nwalk = ["pikachu"]\n')
        earlier = (self.out / "pokemon-kanto.glsl").read_text()

        def offline(url):
            if "sprites/items" in url:
                raise ShaderError(f"cannot download {url}: the network is unreachable")
            return self.files.get(url)

        code, stderr = self.run_main('balls = ["poke-ball"]\n[kanto]\nwalk = ["pikachu"]\n', download=offline)

        self.assertEqual(code, 1)
        self.assertIn("the network is unreachable", stderr)
        self.assertEqual((self.out / "pokemon-kanto.glsl").read_text(), earlier)

    # Equivalence Class: an icon larger than the cell — exit 1, the ball and its size on stderr, nothing cached
    def test_oversized_icon_fails(self):
        self.files[f"{ITEMS}/strange-ball.png"] = icon_png(33, 33, {(0, 0): 1}, [RED])

        code, stderr = self.run_main('balls = ["strange-ball"]\n[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 1)
        self.assertIn("strange-ball", stderr)
        self.assertIn("33x33", stderr)
        self.assertFalse((self.ball_cache / "strange-ball.png").exists())

    # Equivalence Class: a config whose sprites the source has — exit 0 and a shader for each generation
    def test_every_generation_becomes_a_shader(self):
        code, _ = self.run_main(
            '[kanto]\nwalk = ["pikachu"]\nfly = ["zubat"]\n\n[johto]\nwalk = ["pikachu", "pikachu"]\n'
        )

        self.assertEqual(code, 0)
        kanto = (self.out / "pokemon-kanto.glsl").read_text()
        johto = (self.out / "pokemon-johto.glsl").read_text()
        self.assertEqual((constant(kanto, "SPRITES"), constant(kanto, "WALKERS")), ("2", "1"))
        self.assertEqual(integers(kanto, "SIDE"), [8, 16])
        self.assertEqual((constant(johto, "SPRITES"), constant(johto, "SPECIES")), ("2", "1"))
        self.assertEqual((self.out / "pokemon.glsl").read_text(), kanto)

    # Equivalence Class: a Ghostty config dump with native blending — the shaders use native colors
    def test_shaders_follow_the_ghostty_config(self):
        code, _ = self.run_main('[kanto]\nwalk = ["pikachu"]\n', "alpha-blending = native\n")

        self.assertEqual(code, 0)
        self.assertEqual(constant((self.out / "pokemon-kanto.glsl").read_text(), "LINEAR"), "false")

    # Equivalence Class: downloaded sprites — a later run needs no download
    def test_second_run_uses_the_cache(self):
        self.run_main('[kanto]\nwalk = ["pikachu"]\n')
        self.files.clear()

        code, _ = self.run_main('[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 0)

    # Equivalence Class: two Pokémon to download — both downloads are in progress at the same time
    def test_pokemon_download_at_the_same_time(self):
        both_started = threading.Barrier(2, timeout=2)

        def download(url):
            if "walk" in url:
                both_started.wait()
            return self.files.get(url)

        code, _ = self.run_main('[kanto]\nwalk = ["pikachu", "zubat"]\n', download=download)

        self.assertEqual(code, 0)

    # Equivalence Class: a Pokémon that the source does not have — exit 1, its name and the pinned source on stderr, nothing written
    def test_unknown_pokemon_fails_without_output(self):
        code, stderr = self.run_main('[kanto]\nwalk = ["pikachu", "missingno"]\n')

        self.assertEqual(code, 1)
        self.assertIn("missingno", stderr)
        self.assertIn("tree/bc761cd4582d5d22072c42bd00f9f18900d464aa/media", stderr)
        self.assertFalse(self.out.exists())

    # Equivalence Class: a failure after an earlier run — exit 1 and the earlier shaders stay as they were
    def test_failure_keeps_the_earlier_shaders(self):
        self.run_main('[kanto]\nwalk = ["pikachu"]\n')
        earlier = (self.out / "pokemon-kanto.glsl").read_text()

        code, _ = self.run_main('[kanto]\nwalk = ["zubat"]\n\n[johto]\nwalk = ["missingno"]\n')

        self.assertEqual(code, 1)
        self.assertEqual((self.out / "pokemon-kanto.glsl").read_text(), earlier)
        self.assertFalse((self.out / "pokemon-johto.glsl").exists())

    # Equivalence Class: a download that fails after an earlier run — exit 1, the reason on stderr, the earlier shaders stay
    def test_download_error_keeps_the_earlier_shaders(self):
        self.run_main('[kanto]\nwalk = ["pikachu"]\n')
        earlier = (self.out / "pokemon-kanto.glsl").read_text()

        def offline(url):
            raise ShaderError(f"cannot download {url}: the network is unreachable")

        code, stderr = self.run_main('[kanto]\nwalk = ["pikachu", "zubat"]\n', download=offline)

        self.assertEqual(code, 1)
        self.assertIn("the network is unreachable", stderr)
        self.assertEqual((self.out / "pokemon-kanto.glsl").read_text(), earlier)

    # Equivalence Class: an output directory that cannot be created — exit 1 and the path on stderr
    def test_unwritable_output_directory_fails(self):
        self.out.write_text("a file where the directory should be")

        code, stderr = self.run_main('[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 1)
        self.assertIn(str(self.out), stderr)

    # Equivalence Class: a sprite that the shader cannot hold — exit 1 and its name on stderr
    def test_unsupported_sprite_fails(self):
        self.files[source_url("gen1", "pikachu", "idle")] = sprite_gif(16, {1: 1}, [RED])

        code, stderr = self.run_main('[kanto]\nwalk = ["pikachu"]\n')

        self.assertEqual(code, 1)
        self.assertIn("pikachu", stderr)

    # Equivalence Class: a config that is not valid — exit 1 and the path of the config on stderr
    def test_invalid_config_fails(self):
        code, stderr = self.run_main("[kanto]\n")

        self.assertEqual(code, 1)
        self.assertIn(str(self.config), stderr)

    # Equivalence Class: a theme with another name and label — its own file names, link, success line, and error prefix
    def test_other_theme_names_its_files_and_messages(self):
        arguments = ["--config", str(self.config), "--out-dir", str(self.out), "--cache-dir", str(self.cache)]
        self.config.write_text('[kanto]\nwalk = ["pikachu"]\n', encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = sprite_shader.main(arguments, OTHER, download=self.files.get, shown_config=lambda: None)

        self.assertEqual(code, 0)
        self.assertEqual((self.out / "miffy.glsl").read_text(), (self.out / "miffy-kanto.glsl").read_text())
        self.assertIn("Wrote 1 Miffy shaders to", stdout.getvalue())

        self.config.write_text("[kanto]\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = sprite_shader.main(arguments, OTHER, download=self.files.get, shown_config=lambda: None)

        self.assertEqual(code, 1)
        self.assertTrue(stderr.getvalue().startswith("miffy_shader: "), stderr.getvalue())


def github_url(name, kind):
    return f"https://api.github.com/repos/someone/sprites/contents/sprites/{name}/{kind}.gif?ref={SHA}"


class GithubSourceTest(unittest.TestCase):
    # Equivalence Class: a repository and a commit — one URL template of the contents API at that commit, the listing page, and gh as the download
    def test_source_points_at_the_commit(self):
        source = sprite_shader.github_source("someone/sprites", SHA)

        self.assertEqual(source.commit, SHA)
        self.assertEqual(
            source.urls,
            (f"https://api.github.com/repos/someone/sprites/contents/sprites/{{name}}/{{kind}}.gif?ref={SHA}",),
        )
        self.assertEqual(source.page, f"https://github.com/someone/sprites/tree/{SHA}/sprites")
        self.assertIs(source.download, sprite_shader.gh_download)

    # Equivalence Class: another directory of the repository — the URL template and the listing page name that directory
    def test_source_can_name_another_directory(self):
        source = sprite_shader.github_source("someone/sprites", SHA, "sprites3d")

        self.assertEqual(
            source.urls,
            (f"https://api.github.com/repos/someone/sprites/contents/sprites3d/{{name}}/{{kind}}.gif?ref={SHA}",),
        )
        self.assertEqual(source.page, f"https://github.com/someone/sprites/tree/{SHA}/sprites3d")

    # Equivalence Class: a repository with a second directory, of the sprites with shadows — a second URL template, for that directory at the same commit
    def test_source_can_name_a_directory_with_shadows(self):
        source = sprite_shader.github_source("someone/sprites", SHA, "sprites3d", "sprites3d-shaded")

        self.assertEqual(
            source.shaded_urls,
            (f"https://api.github.com/repos/someone/sprites/contents/sprites3d-shaded/{{name}}/{{kind}}.gif?ref={SHA}",),
        )
        self.assertEqual(source.urls, sprite_shader.github_source("someone/sprites", SHA, "sprites3d").urls)
        self.assertEqual(sprite_shader.github_source("someone/sprites", SHA, "sprites3d").shaded_urls, ())

    # Equivalence Class: a theme without a fixed source that names a directory with shadows — the source of the config, with that directory too
    def test_theme_directory_with_shadows_goes_into_the_source_of_the_config(self):
        configured = sprite_shader.Config(
            scale=1.0, opacity=1.0, speed=1.0, segment=1.0, contrast=1.0, generations=(),
            repository="someone/sprites", commit=SHA,
        )
        theme = dataclasses.replace(GITHUB, directory="sprites3d", shaded_directory="sprites3d-shaded")

        self.assertEqual(
            sprite_shader.resolve_source(theme, configured),
            sprite_shader.github_source("someone/sprites", SHA, "sprites3d", "sprites3d-shaded"),
        )
        self.assertIsNone(GITHUB.shaded_directory)
        self.assertEqual(sprite_shader.resolve_source(GITHUB, configured).shaded_urls, ())

    # Equivalence Class: a theme without a fixed source that names a directory — the source of the config, in that directory
    def test_theme_directory_goes_into_the_source_of_the_config(self):
        configured = sprite_shader.Config(
            scale=1.0, opacity=1.0, speed=1.0, segment=1.0, contrast=1.0, generations=(),
            repository="someone/sprites", commit=SHA,
        )
        theme = sprite_shader.Theme(
            "miffy3d", "Miffy 3D", "character", "characters", "group", None, directory="sprites3d", config="miffy"
        )

        self.assertEqual(
            sprite_shader.resolve_source(theme, configured),
            sprite_shader.github_source("someone/sprites", SHA, "sprites3d"),
        )
        self.assertEqual((GITHUB.directory, GITHUB.config), ("sprites", None))

    # Equivalence Class: a theme with a fixed source, and one without — the fixed source, and the source of the config
    def test_theme_source_wins_over_the_config(self):
        fixed = sprite_shader.Config(scale=1.0, opacity=1.0, speed=1.0, segment=1.0, contrast=1.0, generations=())
        configured = sprite_shader.Config(
            scale=1.0, opacity=1.0, speed=1.0, segment=1.0, contrast=1.0, generations=(),
            repository="someone/sprites", commit=SHA,
        )

        self.assertIs(sprite_shader.resolve_source(THEME, fixed), POKEMON_SOURCE)
        self.assertEqual(
            sprite_shader.resolve_source(GITHUB, configured), sprite_shader.github_source("someone/sprites", SHA)
        )


class GithubMainTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.directory / "miffy.toml"
        self.out = self.directory / "shaders"
        self.cache = self.directory / "cache"
        self.files = {
            github_url("bunny", "walk"): sprite_gif(8, {0: 1}, [RED]),
            github_url("bunny", "idle"): sprite_gif(8, {1: 1}, [RED]),
        }
        self.requested = []

    def download(self, url):
        self.requested.append(url)
        return self.files.get(url)

    def unavailable(self, url):
        raise sprite_shader.SourceUnavailable("gh is not logged in: run gh auth login, then ghostty/apply.sh again")

    def run_main(self, tables='[home]\nwalk = ["bunny"]\n', commit=SHA, cache_dir=True, **options):
        self.config.write_text(f'repository = "someone/sprites"\ncommit = "{commit}"\n{tables}', encoding="utf-8")
        arguments = ["--config", str(self.config), "--out-dir", str(self.out)]
        if cache_dir:
            arguments += ["--cache-dir", str(self.cache)]
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = sprite_shader.main(arguments, GITHUB, shown_config=lambda: None, **options)
        return code, stdout.getvalue(), stderr.getvalue()

    # Equivalence Class: a config with a repository and a commit — exit 0, and the sprites are asked for at that commit
    def test_sprites_come_from_the_repository_of_the_config(self):
        code, _, _ = self.run_main(download=self.download)

        self.assertEqual(code, 0)
        self.assertTrue((self.out / "miffy-home.glsl").is_file())
        self.assertEqual(self.requested, [github_url("bunny", "walk"), github_url("bunny", "idle")])

    # Equivalence Class: every sprite in the cache — exit 0 without a download
    def test_cached_sprites_need_no_download(self):
        self.run_main(download=self.download)

        def no_download(url):
            raise AssertionError(f"downloaded {url}")

        code, _, _ = self.run_main(download=no_download)

        self.assertEqual(code, 0)

    # Equivalence Class: a source that this machine cannot use — exit 3, one line on stdout with the reason and the next step, nothing on stderr, nothing written
    def test_unavailable_source_skips(self):
        code, stdout, stderr = self.run_main(download=self.unavailable)

        self.assertEqual(code, 3)
        self.assertEqual(code, sprite_shader.SKIPPED)
        self.assertEqual(
            stdout,
            "Skipped the Miffy shaders: gh is not logged in: run gh auth login, then ghostty/apply.sh again. "
            "If someone/sprites is not your repository, you cannot read it: "
            f"to use your own sprites, set repository and commit in {self.config}\n",
        )
        self.assertEqual(stderr, "")
        self.assertFalse(self.out.exists())

    # Equivalence Class: a source that becomes unavailable after an earlier run — exit 3 and the earlier shaders stay
    def test_skip_keeps_the_earlier_shaders(self):
        self.run_main(download=self.download)
        earlier = (self.out / "miffy-home.glsl").read_text()
        for path in self.cache.iterdir():
            path.unlink()

        code, _, _ = self.run_main(download=self.unavailable)

        self.assertEqual(code, 3)
        self.assertEqual((self.out / "miffy-home.glsl").read_text(), earlier)

    # Equivalence Class: a name that the readable repository does not have — exit 1 with the name and the listing of the commit, nothing written
    def test_unknown_character_fails_with_the_listing(self):
        code, _, stderr = self.run_main('[home]\nwalk = ["bunny", "ghost"]\n', download=self.download)

        self.assertEqual(code, 1)
        self.assertIn("ghost", stderr)
        self.assertIn(f"https://github.com/someone/sprites/tree/{SHA}/sprites", stderr)
        self.assertFalse(self.out.exists())

    # Equivalence Class: a commit that is not a full SHA — exit 1 with the setting on stderr, before any download
    def test_malformed_source_fails_before_any_download(self):
        code, _, stderr = self.run_main(commit="abc123", download=self.download)

        self.assertEqual(code, 1)
        self.assertIn("commit", stderr)
        self.assertEqual(self.requested, [])

    # Equivalence Class: no download given — gh_download fetches the sprites
    def test_gh_is_the_default_download(self):
        with mock.patch.object(sprite_shader, "gh_download", self.download):
            code, _, _ = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(len(self.requested), 2)

    # Equivalence Class: no --cache-dir — the cache of the theme and of the commit in the config
    def test_default_cache_follows_the_commit(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.directory / "xdg")}):
            code, _, _ = self.run_main(cache_dir=False, download=self.download)

        self.assertEqual(code, 0)
        self.assertTrue((self.directory / "xdg" / "dotfiles" / "miffy-sprites" / SHA / "bunny_walk.gif").is_file())


if __name__ == "__main__":
    unittest.main()
