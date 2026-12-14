"""Invariant scientific-image duplication detector.

Pure Python grids only: no Pillow and no OpenCV. Matching is invariant to
the eight dihedral symmetries, to per-channel affine recolor
(zero-mean / unit-variance, including a channel-averaged structure field),
and to translated crops. A gradient-magnitude dHash confirms each hit.

Scores near 1 are exact structural copies. Unrelated panels, including
independent noise fields, stay below the acceptance threshold.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from pathlib import Path


DIHEDRAL_NAMES = (
    "rot0",
    "rot90",
    "rot180",
    "rot270",
    "flip_h",
    "flip_v",
    "flip_h+rot90",
    "flip_v+rot90",
)

_REFLECTIONS = frozenset({"flip_h", "flip_v", "flip_h+rot90", "flip_v+rot90"})
_ROTATION = {
    "rot0": "rot0",
    "rot90": "rot90",
    "rot180": "rot180",
    "rot270": "rot270",
    "flip_h": "rot0",
    "flip_v": "rot0",
    "flip_h+rot90": "rot90",
    "flip_v+rot90": "rot90",
}

# Acceptance is strict so independent panels do not collide. Exact synthetic
# copies land above 0.999; the published threshold leaves float slack only.
DEFAULT_NCC_THRESHOLD = 0.99
DEFAULT_GRAD_THRESHOLD = 0.99
DEFAULT_HASH_SLACK = 4


@dataclass(frozen=True)
class ImageCandidate:
    """One ordered pair and the transform that maps the left image onto the right."""

    left_id: str
    right_id: str
    transform: str
    dihedral: str
    rotation: str
    flip_h: bool
    recolor: bool
    crop: tuple[int, int] | None
    similarity: float
    confidence: float
    gradient_similarity: float
    hash_distance: int

    def as_dict(self) -> dict:
        crop = None if self.crop is None else {"x": self.crop[0], "y": self.crop[1]}
        return {
            "left_id": self.left_id,
            "right_id": self.right_id,
            "transform": self.transform,
            "dihedral": self.dihedral,
            "rotation": self.rotation,
            "flip_h": self.flip_h,
            "recolor": self.recolor,
            "crop": crop,
            "similarity": self.similarity,
            "confidence": self.confidence,
            "gradient_similarity": self.gradient_similarity,
            "hash_distance": self.hash_distance,
        }


@dataclass
class _Prepared:
    image_id: str
    h: int
    w: int
    mode: str
    channels: list[list[float]]
    structure: list[float]


def _dims(pixels) -> tuple[int, int]:
    if not pixels or not pixels[0]:
        raise ValueError("image is empty")
    height = len(pixels)
    width = len(pixels[0])
    if any(len(row) != width for row in pixels):
        raise ValueError("image rows have unequal length")
    return height, width


def transform_pixels(pixels, name: str):
    """Return a new grid under one dihedral symmetry."""
    if name not in DIHEDRAL_NAMES:
        raise ValueError(f"unknown dihedral {name!r}")
    height, width = _dims(pixels)
    if name == "rot0":
        return [list(row) for row in pixels]
    if name == "rot90":
        return [[pixels[height - 1 - col][row] for col in range(height)] for row in range(width)]
    if name == "rot180":
        return [list(reversed(row)) for row in reversed(pixels)]
    if name == "rot270":
        return [[pixels[col][width - 1 - row] for col in range(height)] for row in range(width)]
    if name == "flip_h":
        return [list(reversed(row)) for row in pixels]
    if name == "flip_v":
        return [list(row) for row in reversed(pixels)]
    if name == "flip_h+rot90":
        return transform_pixels(transform_pixels(pixels, "flip_h"), "rot90")
    return transform_pixels(transform_pixels(pixels, "flip_v"), "rot90")


def crop_pixels(pixels, x: int, y: int, width: int, height: int):
    """Crop a rectangle. ``x`` is the column and ``y`` is the row of the top-left."""
    src_h, src_w = _dims(pixels)
    if width <= 0 or height <= 0:
        raise ValueError("crop must have positive size")
    if x < 0 or y < 0 or x + width > src_w or y + height > src_h:
        raise ValueError("crop extends outside the image")
    return [list(row[x : x + width]) for row in pixels[y : y + height]]


def affine_pixels(pixels, scale: float, offset: float):
    """Apply ``scale * value + offset`` on every channel. Values are not clipped."""
    height, width = _dims(pixels)
    sample = pixels[0][0]
    out = []
    if isinstance(sample, (tuple, list)):
        for row in pixels:
            out.append([tuple(scale * float(c) + offset for c in px[:3]) for px in row])
    else:
        for row in pixels:
            out.append([scale * float(px) + offset for px in row])
    if len(out) != height or len(out[0]) != width:
        raise ValueError("affine changed the image shape")
    return out


def recolor_pixels(pixels, scales: tuple[float, float, float], offsets: tuple[float, float, float]):
    """Map each pixel through an independent affine per RGB channel.

    A grayscale grid is expanded to three channels first, so a later
    luminance mix stays an affine image of the original panel whenever the
    channel weights do not cancel.
    """
    _dims(pixels)
    sr, sg, sb = scales
    otr, og, ob = offsets
    out = []
    sample = pixels[0][0]
    if isinstance(sample, (tuple, list)):
        for row in pixels:
            painted = []
            for px in row:
                painted.append(
                    (
                        sr * float(px[0]) + otr,
                        sg * float(px[1]) + og,
                        sb * float(px[2]) + ob,
                    )
                )
            out.append(painted)
        return out
    for row in pixels:
        painted = []
        for px in row:
            value = float(px)
            painted.append((sr * value + otr, sg * value + og, sb * value + ob))
        out.append(painted)
    return out


def _flatten_channels(pixels) -> tuple[int, int, str, list[list[float]]]:
    height, width = _dims(pixels)
    sample = pixels[0][0]
    count = height * width
    if isinstance(sample, (tuple, list)):
        if len(sample) < 3:
            raise ValueError("color image needs 3 channels")
        channels = [[0.0] * count for _ in range(3)]
        for y in range(height):
            row = pixels[y]
            for x in range(width):
                px = row[x]
                index = y * width + x
                channels[0][index] = float(px[0])
                channels[1][index] = float(px[1])
                channels[2][index] = float(px[2])
        return height, width, "RGB", channels
    channel = [0.0] * count
    for y in range(height):
        row = pixels[y]
        base = y * width
        for x in range(width):
            channel[base + x] = float(row[x])
    return height, width, "L", [channel]


def _zscore(values: list[float]) -> list[float]:
    count = len(values)
    if count == 0:
        return []
    mean = sum(values) / count
    second = sum((value - mean) * (value - mean) for value in values) / count
    if second <= 1e-18:
        return [0.0] * count
    inv = 1.0 / math.sqrt(second)
    return [(value - mean) * inv for value in values]


def _structure(channels: list[list[float]]) -> list[float]:
    """Channel-invariant field: mean of per-channel zero-mean unit-variance planes."""
    count = len(channels[0])
    acc = [0.0] * count
    used = 0
    for channel in channels:
        scored = _zscore(channel)
        if sum(value * value for value in scored) < 1e-8:
            continue
        used += 1
        for index, value in enumerate(scored):
            acc[index] += value
    if used == 0:
        return acc
    inv = 1.0 / used
    return [value * inv for value in acc]


def _extract(plane: list[float], width: int, x: int, y: int, win_w: int, win_h: int) -> list[float]:
    out = [0.0] * (win_w * win_h)
    cursor = 0
    for row in range(win_h):
        base = (y + row) * width + x
        for col in range(win_w):
            out[cursor] = plane[base + col]
            cursor += 1
    return out


def _local_structure(channels: list[list[float]], width: int, x: int, y: int, win_w: int, win_h: int) -> list[float]:
    windows = [_extract(channel, width, x, y, win_w, win_h) for channel in channels]
    return _structure(windows)


def _apply_plane(plane: list[float], height: int, width: int, name: str) -> tuple[list[float], int, int]:
    if name == "rot0":
        return plane, height, width
    if name == "rot90":
        out = [0.0] * (height * width)
        for row in range(width):
            for col in range(height):
                out[row * height + col] = plane[(height - 1 - col) * width + row]
        return out, width, height
    if name == "rot180":
        out = [0.0] * (height * width)
        for row in range(height):
            for col in range(width):
                out[row * width + col] = plane[(height - 1 - row) * width + (width - 1 - col)]
        return out, height, width
    if name == "rot270":
        out = [0.0] * (height * width)
        for row in range(width):
            for col in range(height):
                out[row * height + col] = plane[col * width + (width - 1 - row)]
        return out, width, height
    if name == "flip_h":
        out = [0.0] * (height * width)
        for row in range(height):
            for col in range(width):
                out[row * width + col] = plane[row * width + (width - 1 - col)]
        return out, height, width
    if name == "flip_v":
        out = [0.0] * (height * width)
        for row in range(height):
            out[row * width : (row + 1) * width] = plane[(height - 1 - row) * width : (height - row) * width]
        return out, height, width
    if name == "flip_h+rot90":
        flipped, fh, fw = _apply_plane(plane, height, width, "flip_h")
        return _apply_plane(flipped, fh, fw, "rot90")
    flipped, fh, fw = _apply_plane(plane, height, width, "flip_v")
    return _apply_plane(flipped, fh, fw, "rot90")


def _transform_prepared(image: _Prepared, name: str) -> _Prepared:
    channels = []
    height, width = image.h, image.w
    for channel in image.channels:
        transformed, height, width = _apply_plane(channel, image.h, image.w, name)
        channels.append(transformed)
    structure, sh, sw = _apply_plane(image.structure, image.h, image.w, name)
    if (sh, sw) != (height, width):
        raise ValueError("channel and structure transforms diverged")
    return _Prepared(image.image_id, height, width, image.mode, channels, structure)


def _ncc(left: list[float], right: list[float]) -> float:
    count = len(left)
    if count == 0 or count != len(right):
        return 0.0
    mean_l = sum(left) / count
    mean_r = sum(right) / count
    acc = 0.0
    var_l = 0.0
    var_r = 0.0
    for a, b in zip(left, right):
        da = a - mean_l
        db = b - mean_r
        acc += da * db
        var_l += da * da
        var_r += db * db
    if var_l <= 1e-12 or var_r <= 1e-12:
        return 0.0
    return acc / math.sqrt(var_l * var_r)


def _gradient_magnitude(plane: list[float], height: int, width: int) -> list[float]:
    """Sobel magnitude with edge pixels repeated. Scale cancels in later NCC."""
    mag = [0.0] * (height * width)

    def at(y: int, x: int) -> float:
        if y < 0:
            y = 0
        elif y >= height:
            y = height - 1
        if x < 0:
            x = 0
        elif x >= width:
            x = width - 1
        return plane[y * width + x]

    for y in range(height):
        for x in range(width):
            gx = (
                -at(y - 1, x - 1)
                + at(y - 1, x + 1)
                - 2.0 * at(y, x - 1)
                + 2.0 * at(y, x + 1)
                - at(y + 1, x - 1)
                + at(y + 1, x + 1)
            )
            gy = (
                -at(y - 1, x - 1)
                - 2.0 * at(y - 1, x)
                - at(y - 1, x + 1)
                + at(y + 1, x - 1)
                + 2.0 * at(y + 1, x)
                + at(y + 1, x + 1)
            )
            mag[y * width + x] = math.hypot(gx, gy)
    return mag


def _dhash(plane: list[float], height: int, width: int, hash_size: int = 8) -> int:
    """Difference hash on a box-downsampled gradient field. 64 bits."""
    target_w = hash_size + 1
    target_h = hash_size
    small = [0.0] * (target_w * target_h)
    for j in range(target_h):
        y0 = (j * height) // target_h
        y1 = max(y0 + 1, ((j + 1) * height) // target_h)
        for i in range(target_w):
            x0 = (i * width) // target_w
            x1 = max(x0 + 1, ((i + 1) * width) // target_w)
            acc = 0.0
            seen = 0
            for y in range(y0, y1):
                row = y * width
                for x in range(x0, x1):
                    acc += plane[row + x]
                    seen += 1
            small[j * target_w + i] = acc / seen
    bits = 0
    bit = 0
    for j in range(target_h):
        row = j * target_w
        for i in range(hash_size):
            if small[row + i] < small[row + i + 1]:
                bits |= 1 << bit
            bit += 1
    return bits


def _hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _mean_std(plane: list[float], width: int, x: int, y: int, win_w: int, win_h: int) -> tuple[float, float]:
    count = win_w * win_h
    total = 0.0
    total_sq = 0.0
    for row in range(win_h):
        base = (y + row) * width + x
        for col in range(win_w):
            value = plane[base + col]
            total += value
            total_sq += value * value
    mean = total / count
    var = max(0.0, total_sq / count - mean * mean)
    return mean, math.sqrt(var)


def _is_recolor(query: _Prepared, target: _Prepared, x: int, y: int, win_w: int, win_h: int) -> bool:
    """True when the aligned panels differ by more than a geometric copy."""
    if query.mode != target.mode or len(query.channels) != len(target.channels):
        return True
    for q_plane, t_plane in zip(query.channels, target.channels):
        q_mean, q_std = _mean_std(q_plane, query.w, 0, 0, query.w, query.h)
        t_mean, t_std = _mean_std(t_plane, target.w, x, y, win_w, win_h)
        if abs(q_mean - t_mean) > 0.05:
            return True
        denom = max(q_std, t_std, 1e-9)
        if abs(q_std - t_std) > 0.02 * denom:
            return True
    return False


def _format_transform(dihedral: str, recolor: bool, crop: tuple[int, int] | None) -> str:
    parts: list[str] = []
    if crop is not None:
        parts.append(f"crop({crop[0]},{crop[1]})")
    if dihedral != "rot0":
        parts.append(dihedral)
    if recolor:
        parts.append("recolor")
    if not parts:
        parts.append("rot0")
    return "+".join(parts)


def calibrate_confidence(similarity: float, *, threshold: float = DEFAULT_NCC_THRESHOLD) -> float:
    """Monotone map from an accepted NCC onto a confidence in ``[0.80, 0.99]``.

    The curve is fixed, not fit on author data. A perfect structural copy
    scores 0.99 so a later risk gate still has room above the point estimate.
    """
    if not math.isfinite(similarity):
        return 0.0
    capped = min(max(similarity, 0.0), 1.0)
    if capped < threshold:
        if threshold <= 0:
            return 0.0
        return max(0.0, 0.8 * capped / threshold)
    span = max(1.0 - threshold, 1e-9)
    unit = min(max((capped - threshold) / span, 0.0), 1.0)
    return 0.8 + 0.19 * unit


def _prepare(image_id: str, pixels) -> _Prepared:
    height, width, mode, channels = _flatten_channels(pixels)
    return _Prepared(image_id, height, width, mode, channels, _structure(channels))


def _confirm(query_struct: list[float], window_struct: list[float], qh: int, qw: int, grad_threshold: float, hash_slack: int):
    similarity = abs(_ncc(query_struct, window_struct))
    q_mag = _gradient_magnitude(query_struct, qh, qw)
    w_mag = _gradient_magnitude(window_struct, qh, qw)
    grad = abs(_ncc(q_mag, w_mag))
    distance = _hamming(_dhash(q_mag, qh, qw), _dhash(w_mag, qh, qw))
    ok = similarity >= 0.0 and grad >= grad_threshold and distance <= hash_slack
    return ok, similarity, grad, distance


def _consider(best, *, similarity, forward, grad, distance, payload):
    if best is None or similarity > best[0] + 1e-9 or (
        abs(similarity - best[0]) <= 1e-9 and forward and not best[1]
    ):
        return (similarity, forward, grad, distance, payload)
    return best


def scan_images(
    images,
    *,
    ncc_threshold: float = DEFAULT_NCC_THRESHOLD,
    grad_threshold: float = DEFAULT_GRAD_THRESHOLD,
    hash_slack: int = DEFAULT_HASH_SLACK,
    min_side: int = 12,
) -> list[ImageCandidate]:
    """Find transformed copies. ``images`` is ``(id, grid)`` pairs or dicts.

    Each hit is the best alignment of that pair. A pair is emitted only when
    normalized cross-correlation, gradient-magnitude agreement, and the
    gradient dHash all clear their thresholds.
    """
    prepared: list[_Prepared] = []
    for item in images:
        if isinstance(item, dict):
            prepared.append(_prepare(str(item["id"]), item["pixels"]))
        else:
            image_id, pixels = item
            prepared.append(_prepare(str(image_id), pixels))

    found: list[ImageCandidate] = []
    for i in range(len(prepared)):
        for j in range(i + 1, len(prepared)):
            hit = _best_pair(
                prepared[i],
                prepared[j],
                ncc_threshold=ncc_threshold,
                grad_threshold=grad_threshold,
                hash_slack=hash_slack,
                min_side=min_side,
            )
            if hit is not None:
                found.append(hit)
    return found


def _best_pair(left: _Prepared, right: _Prepared, *, ncc_threshold, grad_threshold, hash_slack, min_side):
    best = None
    for forward, query, target in ((True, left, right), (False, right, left)):
        for name in DIHEDRAL_NAMES:
            transformed = query if name == "rot0" else _transform_prepared(query, name)
            if transformed.h < min_side or transformed.w < min_side:
                continue
            if transformed.h > target.h or transformed.w > target.w:
                continue
            positions = [(0, 0)]
            proper_crop = transformed.h != target.h or transformed.w != target.w
            if proper_crop:
                positions = [
                    (x, y)
                    for y in range(target.h - transformed.h + 1)
                    for x in range(target.w - transformed.w + 1)
                ]
            query_struct = transformed.structure
            for x, y in positions:
                if proper_crop:
                    window = _local_structure(target.channels, target.w, x, y, transformed.w, transformed.h)
                else:
                    window = target.structure
                similarity = abs(_ncc(query_struct, window))
                if similarity < ncc_threshold:
                    continue
                ok, similarity, grad, distance = _confirm(
                    query_struct,
                    window,
                    transformed.h,
                    transformed.w,
                    grad_threshold,
                    hash_slack,
                )
                if not ok or similarity < ncc_threshold:
                    continue
                best = _consider(
                    best,
                    similarity=similarity,
                    forward=forward,
                    grad=grad,
                    distance=distance,
                    payload=(name, transformed, target, x, y, proper_crop, forward),
                )
                if similarity >= 0.999 and distance == 0:
                    break
    if best is None:
        return None
    similarity, _forward, grad, distance, payload = best
    name, transformed, target, x, y, proper_crop, _fwd = payload
    crop = (x, y) if proper_crop else None
    recolor = _is_recolor(transformed, target, x, y, transformed.w, transformed.h)
    # Report the pair in the caller's left/right order. ``dihedral`` is the
    # symmetry applied to whichever image was the query for this alignment.
    return ImageCandidate(
        left_id=left.image_id,
        right_id=right.image_id,
        transform=_format_transform(name, recolor, crop),
        dihedral=name,
        rotation=_ROTATION[name],
        flip_h=name == "flip_h" or name.startswith("flip_h+"),
        recolor=recolor,
        crop=crop,
        similarity=similarity,
        confidence=calibrate_confidence(similarity, threshold=ncc_threshold),
        gradient_similarity=grad,
        hash_distance=distance,
    )


def block_panel(seed: int, height: int = 64, width: int = 64, cells: int = 8):
    """Deterministic high-contrast block panel. Distinct seeds are unrelated."""
    rng = random.Random(seed)
    if height % cells or width % cells:
        raise ValueError("panel size must be divisible by the cell count")
    image = [[0] * width for _ in range(height)]
    cell_h = height // cells
    cell_w = width // cells
    for by in range(cells):
        for bx in range(cells):
            value = rng.randrange(0, 256)
            y0 = by * cell_h
            x0 = bx * cell_w
            for y in range(y0, y0 + cell_h):
                row = image[y]
                for x in range(x0, x0 + cell_w):
                    row[x] = value
    return image


def noise_panel(seed: int, height: int = 64, width: int = 64):
    """Independent uniform noise. A different seed is a different replicate."""
    rng = random.Random(seed)
    return [[rng.randrange(0, 256) for _ in range(width)] for _ in range(height)]


def _clamp_byte(value: float) -> int:
    rounded = int(round(float(value)))
    if rounded < 0:
        return 0
    if rounded > 255:
        return 255
    return rounded


def write_pnm(path, pixels) -> None:
    """Write a binary P5 (gray) or P6 (RGB) file. Values are clipped to 0..255."""
    _dims(pixels)
    height = len(pixels)
    width = len(pixels[0])
    sample = pixels[0][0]
    destination = Path(path)
    if isinstance(sample, (tuple, list)):
        header = f"P6\n{width} {height}\n255\n".encode("ascii")
        body = bytearray()
        for row in pixels:
            for px in row:
                body.append(_clamp_byte(px[0]))
                body.append(_clamp_byte(px[1]))
                body.append(_clamp_byte(px[2]))
    else:
        header = f"P5\n{width} {height}\n255\n".encode("ascii")
        body = bytearray()
        for row in pixels:
            for px in row:
                body.append(_clamp_byte(px))
    destination.write_bytes(header + body)


def _tokenize_header(data: bytes):
    tokens = []
    index = 0
    size = len(data)
    while index < size and len(tokens) < 4:
        byte = data[index]
        if byte in b" \t\r\n":
            index += 1
            continue
        if byte == ord("#"):
            while index < size and data[index] not in b"\r\n":
                index += 1
            continue
        start = index
        while index < size and data[index] not in b" \t\r\n#":
            index += 1
        tokens.append(data[start:index])
    return tokens, index


def read_pnm(path):
    """Read a P2/P3/P5/P6 portable anymap into a gray or RGB grid."""
    data = Path(path).read_bytes()
    tokens, cursor = _tokenize_header(data)
    if len(tokens) < 4:
        raise ValueError("truncated portable anymap header")
    magic = tokens[0].decode("ascii")
    width = int(tokens[1])
    height = int(tokens[2])
    maxval = int(tokens[3])
    if width <= 0 or height <= 0 or maxval <= 0 or maxval >= 65536:
        raise ValueError("invalid portable anymap header")
    if magic in {"P5", "P6"}:
        if cursor < len(data) and data[cursor] in b" \t\r\n":
            cursor += 1
        channels = 1 if magic == "P5" else 3
        expected = width * height * channels * (2 if maxval > 255 else 1)
        raster = data[cursor : cursor + expected]
        if len(raster) < expected:
            raise ValueError("truncated portable anymap raster")
        values = []
        if maxval > 255:
            for offset in range(0, len(raster), 2):
                values.append((raster[offset] << 8) | raster[offset + 1])
        else:
            values = list(raster)
        if magic == "P5":
            return [
                values[row * width : (row + 1) * width]
                for row in range(height)
            ]
        image = []
        for row in range(height):
            base = row * width * 3
            image.append([
                (values[base + 3 * col], values[base + 3 * col + 1], values[base + 3 * col + 2])
                for col in range(width)
            ])
        return image
    if magic not in {"P2", "P3"}:
        raise ValueError(f"unsupported portable anymap magic {magic}")
    body = data[cursor:].decode("ascii")
    numbers = []
    for line in body.splitlines():
        if "#" in line:
            line = line[: line.index("#")]
        numbers.extend(int(part) for part in line.split())
    need = width * height * (1 if magic == "P2" else 3)
    if len(numbers) < need:
        raise ValueError("truncated portable anymap raster")
    if magic == "P2":
        return [numbers[row * width : (row + 1) * width] for row in range(height)]
    image = []
    for row in range(height):
        base = row * width * 3
        image.append([
            (numbers[base + 3 * col], numbers[base + 3 * col + 1], numbers[base + 3 * col + 2])
            for col in range(width)
        ])
    return image
