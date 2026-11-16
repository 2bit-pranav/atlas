"""Where on a PDF page's content stream each piece of text is drawn.

A page is a list of drawing commands, and a reader gives the text back in the
order it is drawn. New text added to a page is drawn last, so it read last:
after a value in a table was replaced, `read_pdf` gave every label first and
the new values at the foot of the page, away from their labels (2026-11-15).
`pdf_edit.py` uses this module to put the commands that draw the new text
where the old text's were: after the text drawn before it, or before the text
drawn after it.

Only what that needs is read: the text objects (BT ... ET), where each starts
on the page, and the transform and clip in force around it. Commands written
for the plain page can then be dropped in at either end of one (`splice`
undoes the transform around them), in a place whose clip shows them: put
after a label in another table cell, the new value was clipped away with that
cell. Anything this scanner does not expect (an inline image) gives None, and
the caller leaves the new text drawn last: correct, just read last.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

Matrix = tuple[float, float, float, float, float, float]
Box = tuple[float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

_SPACE = b"\x00\t\n\x0c\r "
_START = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'\""
_REST = _START + b"0123456789*"
_NUMBER = b"+-.0123456789"
_PATH = {b"m", b"l", b"c", b"v", b"y", b"h"}
_PAINT = {b"n", b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*"}


def mul(m: Matrix, n: Matrix) -> Matrix:
    """`m` then `n`, as PDF multiplies matrices."""
    return (m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3],
            m[2] * n[0] + m[3] * n[2], m[2] * n[1] + m[3] * n[3],
            m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5])


def _matrix(numbers: list[float]) -> Matrix:
    a, b, c, d, e, f = numbers[-6:]
    return (a, b, c, d, e, f)


def inverse(m: Matrix) -> Matrix | None:
    det = m[0] * m[3] - m[1] * m[2]
    if abs(det) < 1e-9:
        return None
    return (m[3] / det, -m[1] / det, -m[2] / det, m[0] / det,
            (m[2] * m[5] - m[3] * m[4]) / det, (m[1] * m[4] - m[0] * m[5]) / det)


@dataclass(frozen=True)
class TextObject:
    """One BT ... ET that draws something."""

    #: Where its first text starts, in the caller's coordinates.
    origin: tuple[float, float]
    #: The offsets of its BT, and just after its ET.
    start: int
    end: int
    #: The transform in force around it.
    ctm: Matrix
    #: The clip in force around it, in the caller's coordinates: None is the whole page.
    clip: Box | None
    #: False when the clip is a shape this scanner does not follow.
    known: bool

    def shows(self, box: Box) -> bool:
        """Whether something drawn in `box` beside this text would be seen."""
        if not self.known:
            return False
        c = self.clip
        return c is None or (c[0] - 0.5 <= box[0] and c[1] - 0.5 <= box[1] and box[2] <= c[2] + 0.5 and box[3] <= c[3] + 0.5)


def _literal(data: bytes, pos: int) -> int:
    """The offset after the literal string that opens at `pos`."""
    depth, pos = 1, pos + 1
    while pos < len(data) and depth:
        c = data[pos]
        if c == 0x5C:          # backslash: the next byte is taken as it is
            pos += 1
        elif c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
        pos += 1
    return pos


def text_objects(data: bytes, to_page: Callable[[float, float], tuple[float, float]]) -> list[TextObject] | None:
    """The stream's text objects in drawing order, or None when it cannot be followed."""
    out: list[TextObject] = []
    # The graphics state that matters here: the transform, the clip, whether the clip is followed.
    state: tuple[Matrix, Box | None, bool] = (IDENTITY, None, True)
    stack: list[tuple[Matrix, Box | None, bool]] = []
    line = IDENTITY
    leading = 0.0
    first: tuple[float, float] | None = None
    began = 0
    numbers: list[float] = []
    path: Box | None = None            # the path so far, when it is one rectangle
    plain = True                       # ... and nothing else
    nested = 0                         # inside [ ] or << >>: operands, not commands
    pos, size = 0, len(data)
    try:
        while pos < size:
            c = data[pos]
            if c in _SPACE:
                pos += 1
            elif c == 0x25:                    # % comment
                while pos < size and data[pos] not in b"\r\n":
                    pos += 1
            elif c == 0x28:
                pos = _literal(data, pos)
            elif c == 0x3C:                    # < hex string, or << dictionary
                if data[pos:pos + 2] == b"<<":
                    nested, pos = nested + 1, pos + 2
                else:
                    pos = data.index(b">", pos) + 1
            elif c == 0x3E:                    # >>
                nested, pos = max(0, nested - 1), pos + 2
            elif c in b"[]":
                nested, pos = max(0, nested + (1 if c == 0x5B else -1)), pos + 1
            elif c == 0x2F:                    # /Name
                pos += 1
                while pos < size and data[pos] not in _SPACE + b"()<>[]{}/%":
                    pos += 1
            elif c in _NUMBER:
                start = pos
                pos += 1
                while pos < size and data[pos] in _NUMBER:
                    pos += 1
                if not nested:
                    numbers.append(float(data[start:pos]))
            elif c in _START:
                start = pos
                pos += 1
                while pos < size and data[pos] in _REST:
                    pos += 1
                if nested:
                    continue
                op = data[start:pos]
                ctm, clip, known = state
                if op == b"BI":                # an inline image: binary data follows
                    return None
                if op == b"q":
                    stack.append(state)
                elif op == b"Q":
                    state = stack.pop() if stack else state
                elif op == b"cm":
                    state = (mul(_matrix(numbers), ctm), clip, known)
                elif op == b"re":
                    x, y, w, h = numbers[-4:]
                    if path is None and plain and abs(ctm[1]) < 1e-6 and abs(ctm[2]) < 1e-6:
                        ax, ay = to_page(*mul((1.0, 0.0, 0.0, 1.0, x, y), ctm)[4:])
                        bx, by = to_page(*mul((1.0, 0.0, 0.0, 1.0, x + w, y + h), ctm)[4:])
                        path = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
                    else:
                        plain = False
                elif op in _PATH:
                    plain = False
                elif op in (b"W", b"W*"):
                    if path is not None and plain:
                        clip = path if clip is None else (max(clip[0], path[0]), max(clip[1], path[1]),
                                                          min(clip[2], path[2]), min(clip[3], path[3]))
                        state = (ctm, clip, known)
                    else:
                        state = (ctm, clip, False)
                elif op in _PAINT:
                    path, plain = None, True
                elif op == b"BT":
                    line, first, began = IDENTITY, None, start
                elif op == b"Tm":
                    line = _matrix(numbers)
                elif op in (b"Td", b"TD"):
                    line = mul((1.0, 0.0, 0.0, 1.0, numbers[-2], numbers[-1]), line)
                    leading = -numbers[-1] if op == b"TD" else leading
                elif op == b"TL":
                    leading = numbers[-1]
                elif op in (b"T*", b"'", b'"'):
                    line = mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), line)
                if op in (b"Tj", b"TJ", b"'", b'"') and first is None:
                    at = mul(line, ctm)
                    first = to_page(at[4], at[5])
                elif op == b"ET" and first is not None:
                    out.append(TextObject(first, began, pos, ctm, clip, known))
                numbers.clear()
            else:
                pos += 1
    except (ValueError, IndexError):
        return None
    return out


def _number(x: float) -> bytes:
    return f"{x:.6f}".rstrip("0").rstrip(".").encode() or b"0"


def splice(data: bytes, inserts: list[tuple[int, Matrix, bytes]]) -> bytes | None:
    """`data` with each (offset, the transform in force there, commands for the plain page) put in."""
    blocks: dict[int, bytes] = {}
    for offset, ctm, commands in inserts:          # several at one place stay in the order given
        back = inverse(ctm)
        if back is None:
            return None
        blocks[offset] = (blocks.get(offset, b"") + b"\nq " + b" ".join(_number(v) for v in back)
                          + b" cm\n" + commands + b"\nQ\n")
    out = data
    for offset in sorted(blocks, reverse=True):
        out = out[:offset] + blocks[offset] + out[offset:]
    return out


__all__ = ["IDENTITY", "Box", "Matrix", "TextObject", "inverse", "mul", "splice", "text_objects"]
