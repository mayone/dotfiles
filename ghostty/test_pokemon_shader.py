import struct
import tempfile
import unittest
from pathlib import Path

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


class LoadConfigTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self, text):
        path = self.directory / "pokemon.toml"
        path.write_text(text, encoding="utf-8")
        return pokemon_shader.load_config(path)

    # Equivalence Class: every setting and two generation tables — the values, and the tables in file order
    def test_settings_and_generations_load_in_file_order(self):
        config = self.load(
            'scale = 2\nopacity = 0.5\nspeed = 30\nsegment = 12.5\n\n'
            '[kanto]\nwalk = ["pikachu", "eevee"]\nfly = ["zubat"]\n\n'
            '[johto]\nwalk = ["pichu"]\n'
        )

        self.assertEqual(
            config,
            pokemon_shader.Config(
                scale=2.0,
                opacity=0.5,
                speed=30.0,
                segment=12.5,
                groups=(
                    pokemon_shader.Group("kanto", ("pikachu", "eevee"), ("zubat",)),
                    pokemon_shader.Group("johto", ("pichu",), ()),
                ),
            ),
        )

    # Equivalence Class: no settings — scale 3, opacity 0.6, speed 24, segment 24
    def test_missing_settings_take_the_defaults(self):
        config = self.load('[kanto]\nfly = ["zubat"]\n')

        self.assertEqual((config.scale, config.opacity, config.speed, config.segment), (3.0, 0.6, 24.0, 24.0))
        self.assertEqual(config.groups, (pokemon_shader.Group("kanto", (), ("zubat",)),))

    # Equivalence Class: names with uppercase letters, digits, and underscores — accepted
    def test_names_of_the_sprite_source_are_accepted(self):
        config = self.load('[gen-4_a]\nwalk = ["mimeJr", "nidoran_female", "porygon2"]\n')

        self.assertEqual(config.groups[0].name, "gen-4_a")
        self.assertEqual(config.groups[0].walk, ("mimeJr", "nidoran_female", "porygon2"))

    # Equivalence Class: opacity of exactly 1 — accepted
    def test_full_opacity_is_accepted(self):
        self.assertEqual(self.load('opacity = 1\n[kanto]\nwalk = ["pikachu"]\n').opacity, 1.0)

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

    # Equivalence Class: text that is not TOML — ShaderError that names the file
    def test_invalid_toml_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "pokemon.toml"):
            self.load("scale = \n")

    # Equivalence Class: a file that does not exist — ShaderError that names the file
    def test_missing_file_is_rejected(self):
        with self.assertRaisesRegex(ShaderError, "missing.toml"):
            pokemon_shader.load_config(self.directory / "missing.toml")

    # Equivalence Class: the pokemon.toml of this repository — loads with at least one generation
    def test_repository_config_loads(self):
        config = pokemon_shader.load_config(Path(__file__).with_name("pokemon.toml"))

        self.assertTrue(config.groups)


class DetectPlatformTest(unittest.TestCase):
    # Equivalence Class: Linux without a Ghostty config dump — linear colors, Y axis up
    def test_linux_defaults_to_linear_colors_and_y_up(self):
        self.assertEqual(
            pokemon_shader.detect_platform("linux", None),
            pokemon_shader.Platform(linear=True, y_down=False),
        )

    # Equivalence Class: macOS without a Ghostty config dump — native colors, Y axis down
    def test_macos_defaults_to_native_colors_and_y_down(self):
        self.assertEqual(
            pokemon_shader.detect_platform("darwin", None),
            pokemon_shader.Platform(linear=False, y_down=True),
        )

    # Equivalence Class: a config dump without alpha-blending — the default of the system
    def test_dump_without_alpha_blending_keeps_the_system_default(self):
        dump = "font-size = 12\ntheme = GitHub Dark\n"

        self.assertTrue(pokemon_shader.detect_platform("linux", dump).linear)
        self.assertFalse(pokemon_shader.detect_platform("darwin", dump).linear)

    # Equivalence Class: alpha-blending = native on Linux — native colors, Y axis still up
    def test_native_blending_on_linux_turns_linear_colors_off(self):
        self.assertEqual(
            pokemon_shader.detect_platform("linux", "font-size = 12\nalpha-blending = native\n"),
            pokemon_shader.Platform(linear=False, y_down=False),
        )

    # Equivalence Class: a linear alpha-blending value on macOS — linear colors, Y axis still down
    def test_linear_blending_on_macos_turns_linear_colors_on(self):
        for value in ("linear", "linear-corrected"):
            with self.subTest(value=value):
                self.assertEqual(
                    pokemon_shader.detect_platform("darwin", f"alpha-blending = {value}\n"),
                    pokemon_shader.Platform(linear=True, y_down=True),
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

        self.assertEqual(pokemon_shader.read_ghostty_config([ghostty]), "alpha-blending = native\n")

    # Equivalence Class: an executable that is missing, then one that works — the output of the second
    def test_missing_executable_falls_through_to_the_next(self):
        ghostty = self.executable("ghostty", "echo second")

        self.assertEqual(
            pokemon_shader.read_ghostty_config([str(self.directory / "absent"), ghostty]), "second\n"
        )

    # Equivalence Class: an executable that exits with an error — None
    def test_failing_executable_gives_none(self):
        ghostty = self.executable("ghostty", "echo broken; exit 1")

        self.assertIsNone(pokemon_shader.read_ghostty_config([ghostty]))

    # Equivalence Class: no executable at all — None
    def test_no_executable_gives_none(self):
        self.assertIsNone(pokemon_shader.read_ghostty_config([]))


if __name__ == "__main__":
    unittest.main()
