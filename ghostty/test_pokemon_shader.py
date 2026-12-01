import struct
import unittest

import pokemon_shader
from pokemon_shader import ShaderError

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
WHITE = (255, 255, 255)


def lzw_encode(min_code_size, indexes):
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
    for index in indexes:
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


def make_gif(side, frames, palette, *, height=None):
    bits, table = color_table(palette)
    out = bytearray(b"GIF89a")
    out += struct.pack("<HHBBB", side, side if height is None else height, 0x80 | (bits - 1), 0, 0)
    out += table
    for frame in frames:
        transparent = frame.get("transparent")
        packed = (frame.get("disposal", 0) << 2) | (transparent is not None)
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
        out += bytes([min_code_size]) + sub_blocks(lzw_encode(min_code_size, frame["pixels"]))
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


class DecodeGifTest(unittest.TestCase):
    # Equivalence Class: one full-canvas frame without transparency — every pixel is its palette color
    def test_single_frame_maps_each_index_to_its_palette_color(self):
        pixels = filled(8, 0)
        pixels[0] = 1
        pixels[63] = 2

        side, frames = pokemon_shader.decode_gif(make_gif(8, [{"pixels": pixels}], [RED, GREEN, BLUE]))

        self.assertEqual(side, 8)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0], GREEN)
        self.assertEqual(frames[0][1], RED)
        self.assertEqual(frames[0][63], BLUE)

    # Equivalence Class: a frame with a transparent index on an empty canvas — those pixels are None
    def test_transparent_index_leaves_the_pixel_empty(self):
        pixels = filled(8, 0)
        pixels[9] = 1

        _, frames = pokemon_shader.decode_gif(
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

        _, frames = pokemon_shader.decode_gif(gif)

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

        _, frames = pokemon_shader.decode_gif(gif)

        self.assertEqual(frames[1][0], GREEN)
        self.assertEqual(frames[1][5], BLUE)

    # Equivalence Class: a frame disposed to the background — its rectangle is empty in the next frame
    def test_disposal_to_background_clears_the_frame_rectangle(self):
        gif = make_gif(
            8,
            [
                {"pixels": [1] * 16, "width": 4, "height": 4, "disposal": 2},
                {"pixels": [2] * 4, "left": 6, "top": 6, "width": 2, "height": 2},
            ],
            [RED, GREEN, BLUE],
        )

        _, frames = pokemon_shader.decode_gif(gif)

        self.assertEqual(frames[0][0], GREEN)
        self.assertIsNone(frames[1][0])
        self.assertEqual(frames[1][6 * 8 + 6], BLUE)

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

        _, frames = pokemon_shader.decode_gif(gif)

        self.assertEqual(frames[1][0], GREEN)
        self.assertEqual(frames[2][0], RED)
        self.assertEqual(frames[2][6 * 8 + 6], BLUE)

    # Equivalence Class: a frame with a local color table — the local colors replace the global ones
    def test_local_color_table_overrides_the_global_one(self):
        gif = make_gif(8, [{"pixels": filled(8, 1), "palette": [BLUE, WHITE]}], [RED, GREEN])

        _, frames = pokemon_shader.decode_gif(gif)

        self.assertEqual(frames[0][0], WHITE)

    # Equivalence Class: image data whose codes grow past the first code size — every pixel still decodes
    def test_varied_pixels_decode_after_the_code_size_grows(self):
        palette = [(value * 16, 255 - value * 16, value) for value in range(16)]
        pixels = varied(64, 16)

        side, frames = pokemon_shader.decode_gif(make_gif(64, [{"pixels": pixels}], palette))

        self.assertEqual(side, 64)
        self.assertEqual(frames[0], tuple(palette[index] for index in pixels))

    # Equivalence Class: image data with more strings than the code table holds — later pixels still decode
    def test_varied_pixels_decode_after_the_code_table_is_full(self):
        palette = [(value, value * 2, 255 - value) for value in range(64)]
        pixels = varied(96, 64)

        _, frames = pokemon_shader.decode_gif(make_gif(96, [{"pixels": pixels}], palette))

        self.assertEqual(frames[0], tuple(palette[index] for index in pixels))

    # Equivalence Class: one index repeated across the frame — codes that refer to themselves decode
    def test_repeated_pixels_decode(self):
        _, frames = pokemon_shader.decode_gif(make_gif(8, [{"pixels": filled(8, 1)}], [RED, GREEN]))

        self.assertEqual(frames[0], (GREEN,) * 64)

    # Equivalence Class: bytes that are not a GIF — ShaderError
    def test_other_file_formats_are_rejected(self):
        with self.assertRaises(ShaderError):
            pokemon_shader.decode_gif(b"\x89PNG\r\n\x1a\n" + bytes(64))

    # Equivalence Class: a canvas that is not square — ShaderError that names the size
    def test_non_square_canvas_is_rejected(self):
        gif = make_gif(8, [{"pixels": [0] * 128, "height": 16}], [RED, GREEN], height=16)

        with self.assertRaisesRegex(ShaderError, "8x16"):
            pokemon_shader.decode_gif(gif)

    # Equivalence Class: a side that is not a multiple of 8 — ShaderError that names the size
    def test_side_that_does_not_fill_whole_words_is_rejected(self):
        gif = make_gif(12, [{"pixels": filled(12, 0)}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "12x12"):
            pokemon_shader.decode_gif(gif)

    # Equivalence Class: a side above 96 pixels — ShaderError that names the size
    def test_side_above_the_limit_is_rejected(self):
        gif = make_gif(104, [{"pixels": filled(104, 0)}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "104x104"):
            pokemon_shader.decode_gif(gif)

    # Equivalence Class: a side of exactly 96 pixels — decodes
    def test_side_at_the_limit_decodes(self):
        side, frames = pokemon_shader.decode_gif(make_gif(96, [{"pixels": filled(96, 1)}], [RED, GREEN]))

        self.assertEqual(side, 96)
        self.assertEqual(frames[0][96 * 96 - 1], GREEN)

    # Equivalence Class: an interlaced frame — ShaderError
    def test_interlaced_frame_is_rejected(self):
        gif = make_gif(8, [{"pixels": filled(8, 0), "interlaced": True}], [RED, GREEN])

        with self.assertRaisesRegex(ShaderError, "interlaced"):
            pokemon_shader.decode_gif(gif)

    # Equivalence Class: a file cut off in the middle — ShaderError
    def test_truncated_file_is_rejected(self):
        gif = make_gif(8, [{"pixels": filled(8, 1)}], [RED, GREEN])

        for length in (5, 12, 20, len(gif) - 6):
            with self.subTest(length=length), self.assertRaises(ShaderError):
                pokemon_shader.decode_gif(gif[:length])

    # Equivalence Class: a GIF without any frame — ShaderError
    def test_file_without_frames_is_rejected(self):
        with self.assertRaises(ShaderError):
            pokemon_shader.decode_gif(make_gif(8, [], [RED, GREEN]))

    # Equivalence Class: a frame that reaches outside the canvas — ShaderError
    def test_frame_outside_the_canvas_is_rejected(self):
        gif = make_gif(8, [{"pixels": [1] * 16, "left": 6, "top": 6, "width": 4, "height": 4}], [RED, GREEN])

        with self.assertRaises(ShaderError):
            pokemon_shader.decode_gif(gif)

    # Equivalence Class: a pixel index beyond the color table — ShaderError
    def test_index_beyond_the_color_table_is_rejected(self):
        gif = bytearray(make_gif(8, [{"pixels": filled(8, 3)}], [RED, GREEN, BLUE, WHITE]))
        gif[10] = 0x80
        del gif[13 + 6:13 + 12]

        with self.assertRaises(ShaderError):
            pokemon_shader.decode_gif(bytes(gif))


def sprite_gif(side, colored, palette):
    pixels = filled(side, 0)
    for position, index in colored.items():
        pixels[position] = index
    return make_gif(side, [{"pixels": pixels, "transparent": 0}], [WHITE, *palette])


class BuildSpeciesTest(unittest.TestCase):
    # Equivalence Class: walk and idle frames with overlapping colors — one palette, one index for each color
    def test_walk_and_idle_share_one_palette(self):
        walk = sprite_gif(8, {0: 1, 1: 2}, [RED, GREEN])
        idle = sprite_gif(8, {0: 1, 2: 2}, [GREEN, BLUE])

        species = pokemon_shader.build_species("pikachu", walk, idle)

        self.assertEqual(species.side, 8)
        self.assertEqual(species.palette, (RED, GREEN, BLUE))
        self.assertEqual(species.walk, ((1, 2) + (0,) * 62,))
        self.assertEqual(species.idle, ((2, 0, 3) + (0,) * 61,))

    # Equivalence Class: a sprite with exactly 15 colors — accepted
    def test_fifteen_colors_fit(self):
        palette = [(value, 0, 0) for value in range(1, 16)]
        walk = sprite_gif(8, {position: position + 1 for position in range(15)}, palette)

        species = pokemon_shader.build_species("pikachu", walk, walk)

        self.assertEqual(len(species.palette), 15)

    # Equivalence Class: a sprite with 16 colors across walk and idle — ShaderError that names the sprite
    def test_sixteen_colors_are_rejected(self):
        walk = sprite_gif(8, {position: position + 1 for position in range(15)}, [(value, 0, 0) for value in range(1, 16)])
        idle = sprite_gif(8, {0: 1}, [BLUE])

        with self.assertRaisesRegex(ShaderError, "pikachu.*16 colors"):
            pokemon_shader.build_species("pikachu", walk, idle)

    # Equivalence Class: walk and idle canvases of different sizes — ShaderError that names the sprite
    def test_walk_and_idle_of_different_sizes_are_rejected(self):
        walk = sprite_gif(8, {0: 1}, [RED])
        idle = sprite_gif(16, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "pikachu"):
            pokemon_shader.build_species("pikachu", walk, idle)

    # Equivalence Class: an animation that does not decode — ShaderError that names the sprite and the animation
    def test_decode_failure_names_the_sprite_and_the_animation(self):
        walk = sprite_gif(8, {0: 1}, [RED])

        with self.assertRaisesRegex(ShaderError, "eevee.*idle"):
            pokemon_shader.build_species("eevee", walk, b"not a gif")


class PackFramesTest(unittest.TestCase):
    # Equivalence Class: eight pixels — one word with the first pixel in the lowest four bits
    def test_eight_pixels_fill_one_word_from_the_low_bits(self):
        self.assertEqual(pokemon_shader.pack_frames([(1, 2, 3, 4, 5, 6, 7, 8)]), [0x87654321])

    # Equivalence Class: several frames — words in frame order, then pixel order
    def test_frames_follow_each_other(self):
        first = (1,) + (0,) * 15
        second = (0,) * 8 + (15,) + (0,) * 7

        self.assertEqual(pokemon_shader.pack_frames([first, second]), [0x1, 0x0, 0x0, 0xF])


if __name__ == "__main__":
    unittest.main()
