from math import ceil

from PIL import Image, ImageDraw, ImageFilter

from glyph_forge.services.glyph_text_grid import binary_grid_to_text_grid
from glyph_forge.services.image_threshold import (
    grayscale_grid_to_binary_grid,
    image_to_grayscale_grid,
)
from glyph_forge.services.output_image_limits import (
    OutputImageSizeExceeded,
    validate_output_image_size,
)
from glyph_forge.services.settings import (
    DEFAULT_BACKGROUND_SIZE,
    DEFAULT_CANVAS_GRID_DIVISIONS,
    DEFAULT_FRAME_FONT_SIZE,
    DEFAULT_OUTPUT_FONT_SIZE,
    DEFAULT_X_ICON_SIZE,
    TRANSPARENT_BACKGROUND_COLOR,
    Color,
    GlyphForgeConfig,
)
from glyph_forge.services.text_image_renderer import (
    draw_text,
    render_text_grid_image,
    render_text_image,
    resolve_text_cell_size,
    split_text_lines,
    text_bbox,
)
from glyph_forge.services.unicode_text import repeat_graphemes, split_graphemes

VISIBLE_FRAME_TEXT_LINE_SPACING_RATIO = 1.1
VISIBLE_FRAME_MASK_FILTER_SIZE = 17
PROFILE_FRAME_CANVAS_FILL_RATIO = 1.0
GENERAL_FRAME_CHARS_PER_LINE = 5
MIN_DEFAULT_FRAME_FONT_SIZE = 10


def _validate_glyph_grid_output_size(
    grid_size: tuple[int, int],
    text: str,
    output_font_size: int,
) -> None:
    cell_size = resolve_text_cell_size(text, output_font_size)
    validate_output_image_size((grid_size[0] * cell_size, grid_size[1] * cell_size))


def _build_color_grid(
    binary_grid: list[list[int]],
    config: GlyphForgeConfig,
) -> list[list[Color]]:
    return [
        [
            config.outer_color if binary_value == 1 else config.inner_color
            for binary_value in binary_row
        ]
        for binary_row in binary_grid
    ]


def _maximized_frame_chars_per_line(
    frame_text: str,
    canvas_size: tuple[int, int],
) -> int:
    if not frame_text:
        raise ValueError("frame_text must not be empty")

    best_chars_per_line = 1
    best_font_size = 0
    for chars_per_line in range(1, len(split_graphemes(frame_text)) + 1):
        text_lines = split_text_lines(frame_text, chars_per_line)
        font_size = _largest_fitting_font_size(text_lines, canvas_size)
        if font_size > best_font_size:
            best_chars_per_line = chars_per_line
            best_font_size = font_size
    return best_chars_per_line


def _largest_fitting_font_size(
    text_lines: list[str],
    canvas_size: tuple[int, int],
) -> int:
    low = 1
    high = max(1, canvas_size[1])
    best_font_size = 1
    while low <= high:
        font_size = (low + high) // 2
        text_size = _visible_frame_text_size(text_lines, font_size)
        if text_size[0] <= canvas_size[0] and text_size[1] <= canvas_size[1]:
            best_font_size = font_size
            low = font_size + 1
        else:
            high = font_size - 1
    return best_font_size


def _center_region_size(canvas_size: tuple[int, int]) -> tuple[int, int]:
    return (
        max(1, canvas_size[0] // DEFAULT_CANVAS_GRID_DIVISIONS),
        max(1, canvas_size[1] // DEFAULT_CANVAS_GRID_DIVISIONS),
    )


def _profile_frame_region_size(canvas_size: tuple[int, int]) -> tuple[int, int]:
    return (
        max(1, round(canvas_size[0] * PROFILE_FRAME_CANVAS_FILL_RATIO)),
        max(1, round(canvas_size[1] * PROFILE_FRAME_CANVAS_FILL_RATIO)),
    )


def _frame_image_to_binary_grid(frame_img: Image.Image) -> list[list[int]]:
    rgb_img = frame_img.convert("RGB")
    background_color = rgb_img.getpixel((0, 0))
    return [
        [
            1 if rgb_img.getpixel((x, y)) == background_color else 0
            for x in range(rgb_img.width)
        ]
        for y in range(rgb_img.height)
    ]


def _fit_frame_image_to_output_grid(
    frame_img: Image.Image,
    max_output_size: tuple[int, int],
    cell_size: int,
) -> Image.Image:
    max_grid_size = (
        max(1, max_output_size[0] // cell_size),
        max(1, max_output_size[1] // cell_size),
    )
    if frame_img.width <= max_grid_size[0] and frame_img.height <= max_grid_size[1]:
        return frame_img

    fitted_img = frame_img.copy()
    fitted_img.thumbnail(max_grid_size, Image.Resampling.NEAREST)
    return fitted_img


def _visible_frame_text_size(
    text_lines: list[str],
    font_size: int,
) -> tuple[int, int]:
    line_sizes = [_text_bbox_size(line, font_size) for line in text_lines]
    line_height = max((height for _, height in line_sizes), default=font_size)
    line_spacing = max(1, round(line_height * VISIBLE_FRAME_TEXT_LINE_SPACING_RATIO))
    width = max((width for width, _ in line_sizes), default=font_size)
    height = line_height + line_spacing * (len(text_lines) - 1)
    return max(1, round(width)), max(1, round(height))


def _text_bbox_size(text: str, font_size: int) -> tuple[int, int]:
    left, top, right, bottom = text_bbox(text, font_size)
    return ceil(right - left), ceil(bottom - top)


def _render_center_frame_mask(
    frame_text: str,
    max_chars_per_line: int,
    canvas_size: tuple[int, int],
) -> Image.Image:
    text_lines = split_text_lines(frame_text, max_chars_per_line)
    font_size = _largest_fitting_font_size(text_lines, canvas_size)
    return _draw_frame_mask(text_lines, font_size, canvas_size)


def _draw_frame_mask(
    text_lines: list[str],
    font_size: int,
    canvas_size: tuple[int, int],
) -> Image.Image:
    mask = Image.new("L", canvas_size, 0)
    draw = ImageDraw.Draw(mask)
    line_sizes = [_text_bbox_size(line, font_size) for line in text_lines]
    line_height = max((height for _, height in line_sizes), default=font_size)
    line_spacing = max(1, round(line_height * VISIBLE_FRAME_TEXT_LINE_SPACING_RATIO))
    content_height = line_height + line_spacing * (len(text_lines) - 1)
    y = (mask.height - content_height) / 2
    for line, (line_width, _) in zip(text_lines, line_sizes):
        left, top, _, _ = text_bbox(line, font_size)
        x = (mask.width - line_width) / 2 - left
        draw_text(draw, (x, y - top), line, font_size, fill=255)
        y += line_spacing
    return mask.point(lambda alpha: 255 if alpha else 0)


def _expand_frame_mask(frame_mask: Image.Image) -> Image.Image:
    return frame_mask.filter(ImageFilter.MaxFilter(VISIBLE_FRAME_MASK_FILTER_SIZE))


def _paste_centered(base_img: Image.Image, overlay_img: Image.Image) -> None:
    x = (base_img.width - overlay_img.width) // 2
    y = (base_img.height - overlay_img.height) // 2
    base_img.paste(overlay_img, (x, y), overlay_img)


def render_glyph_art_image(
    frame_text: str,
    inner_text: str,
    outer_text: str,
    *,
    config: GlyphForgeConfig | None = None,
    max_output_size: tuple[int, int] | None = None,
) -> Image.Image:
    if config is None:
        config = GlyphForgeConfig()

    chars_per_line = min(
        GENERAL_FRAME_CHARS_PER_LINE,
        len(split_graphemes(frame_text)),
    )
    text_lines = split_text_lines(frame_text, chars_per_line)
    column_count = max(len(split_graphemes(line)) for line in text_lines)
    row_count = len(text_lines)

    frame_img = render_text_image(
        frame_text,
        column_count,
        row_count,
        config.frame_font_size,
        background_color=config.background_color,
    )
    # Non-default font sizes must not be silently changed to fit the output limit.
    if (
        max_output_size is None
        and config.frame_font_size == DEFAULT_FRAME_FONT_SIZE
        and config.output_font_size == DEFAULT_OUTPUT_FONT_SIZE
    ):
        for font_size in range(
            config.frame_font_size, MIN_DEFAULT_FRAME_FONT_SIZE - 1, -1
        ):
            try:
                _validate_glyph_grid_output_size(
                    frame_img.size, inner_text + outer_text, config.output_font_size
                )
                break
            except OutputImageSizeExceeded:
                if font_size == MIN_DEFAULT_FRAME_FONT_SIZE:
                    raise
                frame_img = render_text_image(
                    frame_text,
                    column_count,
                    row_count,
                    font_size - 1,
                    background_color=config.background_color,
                )
    if max_output_size is not None:
        validate_output_image_size(max_output_size)
        fill_cell_size = resolve_text_cell_size(
            inner_text + outer_text, config.output_font_size
        )
        frame_img = _fit_frame_image_to_output_grid(
            frame_img,
            max_output_size,
            fill_cell_size,
        )
    _validate_glyph_grid_output_size(
        frame_img.size,
        inner_text + outer_text,
        config.output_font_size,
    )
    binary_grid = _frame_image_to_binary_grid(frame_img)
    text_grid = binary_grid_to_text_grid(binary_grid, inner_text, outer_text)
    color_grid = _build_color_grid(binary_grid, config)

    glyph_img = render_text_grid_image(
        text_grid,
        config.output_font_size,
        color_grid=color_grid,
        background_color=(
            TRANSPARENT_BACKGROUND_COLOR
            if max_output_size is not None
            else config.background_color
        ),
    )
    if max_output_size is not None:
        centered_glyph_img = Image.new(
            "RGBA", max_output_size, TRANSPARENT_BACKGROUND_COLOR
        )
        _paste_centered(centered_glyph_img, glyph_img)
        return centered_glyph_img
    return glyph_img


def render_image_frame_art_image(
    frame_img: Image.Image,
    inner_text: str,
    outer_text: str,
    *,
    config: GlyphForgeConfig | None = None,
) -> Image.Image:
    if config is None:
        config = GlyphForgeConfig()

    _validate_glyph_grid_output_size(
        frame_img.size,
        inner_text + outer_text,
        config.output_font_size,
    )
    binary_grid = grayscale_grid_to_binary_grid(image_to_grayscale_grid(frame_img))
    text_grid = binary_grid_to_text_grid(binary_grid, inner_text, outer_text)
    color_grid = _build_color_grid(binary_grid, config)
    return render_text_grid_image(
        text_grid,
        config.output_font_size,
        color_grid=color_grid,
        background_color=config.background_color,
    )


def _fit_image_on_canvas(
    img: Image.Image,
    canvas_size: tuple[int, int],
    background_color: Color,
    outer_text: str,
    outer_color: Color,
    output_font_size: int,
) -> Image.Image:
    fit_size = _center_region_size(canvas_size)
    canvas = _render_outer_text_canvas(
        canvas_size,
        background_color,
        outer_text,
        outer_color,
        output_font_size,
    )
    fitted_img = img.copy()
    fitted_img.thumbnail(fit_size, Image.Resampling.NEAREST)
    _paste_centered(canvas, fitted_img)
    return canvas


def _render_profile_canvas(
    canvas_size: tuple[int, int],
    frame_text: str,
    inner_text: str,
    outer_text: str,
    config: GlyphForgeConfig,
) -> Image.Image:
    validate_output_image_size(canvas_size)
    center_size = _profile_frame_region_size(canvas_size)
    visible_frame_max_chars_per_line = _maximized_frame_chars_per_line(
        frame_text,
        center_size,
    )
    center_mask = _render_center_frame_mask(
        frame_text,
        visible_frame_max_chars_per_line,
        center_size,
    )
    center_mask = _expand_frame_mask(center_mask)
    center_left = (canvas_size[0] - center_size[0]) // 2
    center_top = (canvas_size[1] - center_size[1]) // 2

    profile_img = Image.new("RGBA", canvas_size, config.background_color)
    outer_img = _render_tiled_text_canvas(
        canvas_size,
        outer_text,
        config.outer_color,
        config.output_font_size,
        background_color=TRANSPARENT_BACKGROUND_COLOR,
    )
    inner_img = _render_tiled_text_canvas(
        canvas_size,
        inner_text,
        config.inner_color,
        config.output_font_size,
        background_color=TRANSPARENT_BACKGROUND_COLOR,
    )
    full_mask = Image.new("L", canvas_size, 0)
    full_mask.paste(center_mask, (center_left, center_top))
    outside_mask = full_mask.point(lambda alpha: 0 if alpha else 255)
    _keep_text_alpha_only_in_mask(outer_img, outside_mask)
    _keep_text_alpha_only_in_mask(inner_img, full_mask)
    profile_img.alpha_composite(outer_img)
    profile_img.alpha_composite(inner_img)
    return profile_img


def _keep_text_alpha_only_in_mask(img: Image.Image, mask: Image.Image) -> None:
    clipped_alpha = Image.new("L", img.size, 0)
    clipped_alpha.paste(img.getchannel("A"), mask=mask)
    img.putalpha(clipped_alpha)


def _render_tiled_text_canvas(
    canvas_size: tuple[int, int],
    text: str,
    color: Color,
    output_font_size: int,
    background_color: Color,
) -> Image.Image:
    if not text:
        raise ValueError("text must not be empty")

    cell_size = resolve_text_cell_size(text, output_font_size)
    columns = ceil(canvas_size[0] / cell_size)
    rows = ceil(canvas_size[1] / cell_size)
    graphemes = repeat_graphemes(text, columns * rows)
    text_grid = [
        graphemes[index : index + columns]
        for index in range(0, len(graphemes), columns)
    ]
    img = render_text_grid_image(
        text_grid,
        output_font_size,
        fill=color,
        background_color=background_color,
    )
    return img.crop((0, 0, canvas_size[0], canvas_size[1]))


def _render_outer_text_canvas(
    canvas_size: tuple[int, int],
    background_color: Color,
    outer_text: str,
    outer_color: Color,
    output_font_size: int,
) -> Image.Image:
    if not outer_text:
        raise ValueError("outer_text must not be empty")

    return _render_tiled_text_canvas(
        canvas_size,
        outer_text,
        outer_color,
        output_font_size,
        background_color,
    )


def render_x_icon_image(
    frame_text: str,
    inner_text: str,
    outer_text: str,
    config: GlyphForgeConfig,
) -> Image.Image:
    return _render_profile_canvas(
        DEFAULT_X_ICON_SIZE,
        frame_text,
        inner_text,
        outer_text,
        config,
    )


def render_background_image(
    frame_text: str,
    inner_text: str,
    outer_text: str,
    config: GlyphForgeConfig,
) -> Image.Image:
    return _render_profile_canvas(
        DEFAULT_BACKGROUND_SIZE,
        frame_text,
        inner_text,
        outer_text,
        config,
    )
