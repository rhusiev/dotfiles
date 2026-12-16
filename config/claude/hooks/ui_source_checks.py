"""UI detector rules that match the source of style, markup and component files."""

from __future__ import annotations

import colorsys
import re
from collections.abc import Iterator

from ui_findings import MARKUP_SUFFIXES, SCRIPT_SUFFIXES, Finding, merged
EM_DASH_LIMIT = 8
MIN_FONT_PX = 12
ROOT_FONT_PX = 16
CRUSHED_TRACKING_EM = -0.04
WIDE_SHADOW_PX = 24
HARD_SHADOW_PX = 4
LARGE_RADIUS_PX = 24
PILL_RADIUS_PX = 100
WIDE_TRACKING_EM = 0.05
GLOW_BLUR_PX = 8
JAGGED_CLIP_POINTS = 10
# Declarations that resize or move things when they change on hover
LAYOUT_PROPERTIES = re.compile(
    r"(padding|margin)(-\w+)?|font-(weight|size)|border-width|width|height"
)
# "Not a feature. A platform." and its variants
CONTRAST_SLOGAN = re.compile(
    r"\bNot (?:just |only )?(?:a|an) [^.!?<>{}\n]{2,40}\.\s+(?:A|An|It'?s) \w+"
)
TEMPLATE_LITERAL = re.compile(r"`([^`]*)`")
# A backtick in a comment line would shift the pairing of all later ones
COMMENT_LINE = re.compile(r"^\s*//.*$", re.M)
DEFAULT_FONTS = {
    "inter", "roboto", "geist", "plus jakarta sans", "space grotesk", "fraunces",
}
# Word forms only, so identifiers such as `streamlineData` do not match
COPY_WORDS = re.compile(
    r"\b(streamline|empower|supercharge|world-class|enterprise-grade|"
    r"next-generation|cutting-edge)(?:s|d|ed|ing)?\b", re.I,
)
# A `/*` glued to a word, quote or `*` is a path or MIME glob, not a comment
COMMENT = re.compile(r"(?<![\w\"'*])/\*.*?\*/", re.S)
# The lookbehind lets a match start only at the text start or after a brace.
# Without it, text with no braces takes quadratic time
CSS_BLOCK = re.compile(r"(?<![^{}])([^{}]*)\{([^{}]*)\}")


# (rule, message, pattern) checked on every line
LINE_RULES = [
    ("gradient-text", "gradient text",
     r"background-clip\s*:\s*text|\bbg-clip-text\b"),
    ("purple-gradient", "default purple gradient",
     r"\b(?:from|via|to)-(?:purple|violet|fuchsia)-\d"),
    ("frosted-glass", "frosted glass", r"backdrop-filter\s*:\s*blur|\bbackdrop-blur"),
    ("bounce-easing", "bounce or elastic easing",
     r"\banimate-bounce\b|"
     r"animation(?:-name|-timing-function)?\s*:[^;{}]*\b(?:bounce|elastic)\w*|"
     r"cubic-bezier\(\s*[\d.]+\s*,\s*(?:-[\d.]+|1\.[1-9]\d*|[2-9][\d.]*)\s*,|"
     r"cubic-bezier\([^,()]+,[^,()]+,[^,()]+,\s*(?:-[\d.]+|1\.[1-9]\d*|[2-9][\d.]*)\s*\)"),
    ("pulsing-dot", "pulsing dot, keep only for live data", r"\banimate-ping\b"),
    ("stripe-background", "decorative stripes",
     r"repeating-(?:linear|radial|conic)-gradient\("),
    ("transition-all", "`transition: all` animates layout too",
     r"transition\s*:\s*all\b|\btransition-all\b"),
    ("justified-text", "justified text leaves uneven gaps",
     r"text-align\s*:\s*justify|\btext-justify\b"),
    ("zoom-disabled", "the viewport blocks zoom",
     r"user-scalable\s*=\s*(?:no|0)|maximum-scale\s*=\s*1(?:\.0+)?(?![.\d])"),
]


def line_of(text: str, index: int) -> str:
    """Return the location label for a character index."""
    return f"line {text.count(chr(10), 0, index) + 1}"


def to_px(number: str, unit: str) -> float:
    """Convert a `px`, `rem` or `em` length, assuming the default root size."""
    return float(number) * (1 if unit == "px" else ROOT_FONT_PX)


def hue_and_saturation(color: str) -> tuple[float, float]:
    """Return hue in degrees and HLS saturation of a `#hex` or `rgb()` color."""
    if color.startswith("#"):
        digits = color.lstrip("#")
        if len(digits) <= 4:
            digits = "".join(c * 2 for c in digits)
        channels = [int(digits[i : i + 2], 16) for i in (0, 2, 4)]
    else:
        channels = [float(n) for n in re.findall(r"\d*\.?\d+", color)[:3]]
    if len(channels) < 3:
        return 0, 0
    hue, _, saturation = colorsys.rgb_to_hls(*(n / 255 for n in channels))
    return hue * 360, saturation


def is_purple(color: str) -> bool:
    """Tell whether a color is a saturated purple."""
    hue, saturation = hue_and_saturation(color)
    return 250 <= hue <= 300 and saturation > 0.4


def declarations(body: str) -> dict[str, str]:
    """Parse the `name: value` pairs of one CSS block, last one winning."""
    pairs = (part.split(":", 1) for part in body.split(";") if ":" in part)
    return {name.strip().lower(): value.strip() for name, value in pairs}


def blank_placeholders(body: str) -> str:
    """Space out each `${...}`, braces inside it included, keeping the lines."""
    chars = list(body)
    depth = index = 0
    while index < len(chars):
        if not depth and body.startswith("${", index):
            depth = 1
            chars[index : index + 2] = "  "
            index += 2
            continue
        if depth:
            depth += {"{": 1, "}": -1}.get(body[index], 0)
            if body[index] != "\n":
                chars[index] = " "
        index += 1
    return "".join(chars)


def template_blocks(code: str) -> str:
    """Keep only the template strings of a script, each as one `{}` block.

    Code braces are not CSS blocks. A template string is one, as in styled
    components. Lines and positions are preserved.
    """
    kept = [" " if char != "\n" else char for char in code]
    bare = COMMENT_LINE.sub(lambda m: " " * len(m[0]), code)
    for match in TEMPLATE_LITERAL.finditer(bare):
        body = blank_placeholders(match[1])
        kept[match.start() : match.end()] = "{" + body + "}"
    return "".join(kept)


def css_blocks(
    text: str, suffix: str
) -> Iterator[tuple[int, str, dict[str, str]]]:
    """Yield (index, selector, declarations) of rule blocks and `style` attributes."""
    is_script = suffix in SCRIPT_SUFFIXES | {".jsx", ".tsx"}
    for match in CSS_BLOCK.finditer(template_blocks(text) if is_script else text):
        selector = match[1].strip().splitlines()
        yield match.start(2), selector[-1] if selector else "", declarations(match[2])
    for match in re.finditer(r"\bstyle\s*=\s*\"([^\"]*)\"", text):
        yield match.start(1), "style attribute", declarations(match[1])


def block_problems(
    selector: str, block: dict[str, str]
) -> Iterator[tuple[str, str, str]]:
    """Yield (rule, message, evidence) for declarations that only clash together."""
    radius = re.match(r"(\d*\.?\d+)(px|rem|em)", block.get("border-radius", ""))
    radius_px = to_px(*radius.groups()) if radius else 0
    if LARGE_RADIUS_PX <= radius_px < PILL_RADIUS_PX:
        yield "large-radius", "very large corner radius", block["border-radius"]
    for side in ("border-left", "border-right"):
        width = re.match(r"(\d+)px", block.get(side, ""))
        if radius_px and width and int(width[1]) >= 3:
            yield "side-stripe", "accent stripe on a rounded card", block[side]
    shadow = block.get("box-shadow", "")
    lengths = re.match(r"(-?\d+)(?:px)?\s+(-?\d+)(?:px)?(?:\s+(\d+)(?:px)?)?", shadow)
    if lengths:
        x, y, blur = (int(value or 0) for value in lengths.groups())
        if blur >= WIDE_SHADOW_PX and re.match(r"1px", block.get("border", "")):
            yield "border-plus-shadow", "hairline border and wide soft shadow", shadow
        if blur == 0 and max(abs(x), abs(y)) >= HARD_SHADOW_PX:
            yield "hard-shadow", "hard offset shadow", shadow
    image = block.get("background-image", "") or block.get("background", "")
    tiled = re.search(r"\d+px", block.get("background-size", ""))
    if tiled and image.count("linear-gradient(") >= 2 and "1px" in image:
        yield "grid-background", "decorative grid", block["background-size"]
    tracking = re.match(r"(\d*\.?\d+)em", block.get("letter-spacing", ""))
    if tracking and float(tracking[1]) > WIDE_TRACKING_EM:
        if block.get("text-transform") != "uppercase":
            spacing = block["letter-spacing"]
            yield "wide-tracking", "wide letter spacing on running text", spacing
    if ":hover" in selector and not re.search(r"::?(before|after)", selector):
        moved = sorted(filter(LAYOUT_PROPERTIES.fullmatch, block))
        if moved:
            what = f"{selector} {{{', '.join(moved)}}}"
            yield "hover-shift", "hover changes layout and moves content", what
    # `:focus:not(:focus-visible)` drops the ring for pointers only, which is fine
    outline = block.get("outline", "")
    hides_keyboard_focus = (
        re.search(r":focus(?!-within)", selector)
        and ":not(:focus-visible)" not in selector
    )
    if hides_keyboard_focus and re.match(r"(none|0)\b", outline):
        replacements = {"box-shadow", "border", "border-color", "background"}
        if not (replacements | {"background-color"}) & block.keys():
            yield "no-focus-ring", "focus outline removed, no replacement", selector


def value_problems(block: dict[str, str]) -> Iterator[tuple[str, str, str]]:
    """Yield (rule, message, evidence) for single declarations with bad values."""
    family = block.get("font-family", "").split(",")[0].strip().strip("'\"")
    if family.lower() in DEFAULT_FONTS:
        yield "default-font", "a generator's default font, keep only if chosen", family
    size = re.match(r"(\d*\.?\d+)(px|rem)\b", block.get("font-size", ""))
    if size and 0 < to_px(*size.groups()) < MIN_FONT_PX:
        yield "tiny-text", f"text under {MIN_FONT_PX}px", block["font-size"]
    tracking = re.match(r"(-\d*\.?\d+)em", block.get("letter-spacing", ""))
    if tracking and float(tracking[1]) <= CRUSHED_TRACKING_EM:
        yield "crushed-tracking", "crushed letter spacing", block["letter-spacing"]
    for name in ("box-shadow", "text-shadow"):
        shadow = block.get(name, "")
        glow = re.match(r"0(?:px)?\s+0(?:px)?\s+(\d+)px", shadow)
        color = re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", shadow)
        if glow and color and int(glow[1]) >= GLOW_BLUR_PX:
            if hue_and_saturation(color[0])[1] > 0.4:
                yield "colored-glow", "colored glow", shadow
    clip = block.get("clip-path", "")
    if clip.startswith("path(") or (
        clip.startswith("polygon(") and clip.count(",") + 1 >= JAGGED_CLIP_POINTS
    ):
        yield "jagged-clip-path", "clip path faking a torn or curved edge", clip
    for value in block.values():
        if "radial-gradient(" in value and "transparent" in value:
            colors = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", value)
            if any(hue_and_saturation(color)[1] > 0.4 for color in colors):
                yield "radial-glow", "colored glow or spotlight", value
        if "gradient(" not in value:
            continue
        colors = re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", value)
        if any(map(is_purple, colors)) or re.search(r"\b(purple|violet)\b", value):
            yield "purple-gradient", "default purple gradient", value


def check_source(text: str, suffix: str) -> list[Finding]:
    """Match one file's source. Comments of CSS style are ignored."""
    code = COMMENT.sub(lambda m: "\n" * m[0].count("\n"), text)
    findings = []
    for number, line in enumerate(code.splitlines(), 1):
        for rule, message, pattern in LINE_RULES:
            if match := re.search(pattern, line, re.I):
                findings.append(
                    Finding(rule, message, f"line {number}", match[0].strip())
                )
    for index, selector, block in css_blocks(code, suffix):
        for rule, message, evidence in (
            *block_problems(selector, block),
            *value_problems(block),
        ):
            findings.append(Finding(rule, message, line_of(code, index), evidence))
    if suffix in MARKUP_SUFFIXES:
        for match in COPY_WORDS.finditer(code):
            where = line_of(code, match.start())
            findings.append(Finding("marketing-copy", "filler word", where, match[0]))
        for match in CONTRAST_SLOGAN.finditer(code):
            where = line_of(code, match.start())
            message = "slogan built on a contrast"
            findings.append(Finding("contrast-slogan", message, where, match[0]))
        dashes = code.count("—") + code.count("&mdash;")
        if dashes >= EM_DASH_LIMIT:
            findings.append(Finding("em-dashes", f"{dashes} em dashes in the copy"))
    return merged(findings)
