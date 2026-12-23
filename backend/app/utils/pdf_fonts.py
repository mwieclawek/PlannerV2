"""Shared UTF-8 TrueType font registration helper for ReportLab PDFs with Polish diacritics."""

import logging
import os
from typing import Optional, Tuple

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

logger = logging.getLogger(__name__)

_REGISTERED_FONTS: Optional[Tuple[str, str]] = None

_FONT_CANDIDATES = (
    (
        "DejaVuSans",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "DejaVuSans-Bold",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    (
        "LiberationSans",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "LiberationSans-Bold",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ),
    (
        "ArialPL",
        "/Library/Fonts/Arial.ttf",
        "ArialPL-Bold",
        "/Library/Fonts/Arial Bold.ttf",
    ),
    (
        "ArialPL",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "ArialPL-Bold",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ),
    (
        "ArialPL",
        "C:/Windows/Fonts/arial.ttf",
        "ArialPL-Bold",
        "C:/Windows/Fonts/arialbd.ttf",
    ),
    (
        "SegoeUIPL",
        "C:/Windows/Fonts/segoeui.ttf",
        "SegoeUIPL-Bold",
        "C:/Windows/Fonts/segoeuib.ttf",
    ),
)


def register_polish_pdf_fonts() -> Tuple[str, str]:
    """
    Register a UTF-8 TrueType regular/bold font pair supporting Polish diacritics
    once per process and return `(regular_font_name, bold_font_name)`.
    """
    global _REGISTERED_FONTS
    if _REGISTERED_FONTS is not None:
        return _REGISTERED_FONTS

    for reg_name, reg_path, bold_name, bold_path in _FONT_CANDIDATES:
        if os.path.isfile(reg_path) and os.path.isfile(bold_path):
            try:
                registered = set(pdfmetrics.getRegisteredFontNames())
                if reg_name not in registered:
                    pdfmetrics.registerFont(TTFont(reg_name, reg_path))
                if bold_name not in registered:
                    pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                _REGISTERED_FONTS = (reg_name, bold_name)
                return _REGISTERED_FONTS
            except Exception as exc:
                logger.warning(
                    "[PDF FONTS] Nie udało się zarejestrować pary czcionek %s/%s (%s): %s",
                    reg_path,
                    bold_path,
                    reg_name,
                    exc,
                )

    logger.warning(
        "[PDF FONTS] Nie znaleziono czcionki TTF z polskimi znakami - fallback na Helvetica."
    )
    _REGISTERED_FONTS = ("Helvetica", "Helvetica-Bold")
    return _REGISTERED_FONTS
