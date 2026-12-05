"""Escape text used in static wiki HTML and inline SVG."""

import html

_CONTROL_CODES = (*range(32), 127)
# Outside <pre>, tab, newline and carriage return become a space so words stay apart.
_CONTROL_CHARS = {code: (" " if code in (9, 10, 13) else None) for code in _CONTROL_CODES}
_PRE_CONTROL_CHARS = dict.fromkeys(code for code in _CONTROL_CODES if code not in (9, 10, 13))


def escape_text(value: object, *, preformatted: bool = False) -> str:
    """Remove control characters and escape markup, keeping whitespace in pre text."""
    controls = _PRE_CONTROL_CHARS if preformatted else _CONTROL_CHARS
    return html.escape(str(value).translate(controls), quote=True)
