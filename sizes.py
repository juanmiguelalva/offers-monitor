"""
Normalizador y filtro inteligente de tallas para ropa y calzado.

Reglas por defecto:
  - Ropa superior (polos, camisas, casacas, chompas, poleras): S, M, L
  - Pantalones / jeans / joggers / shorts: 30–34 (incluye 40/30/30, 42/32/32,
    44/34/34, 30x32, W30, W32, W34 y escala EU 40/42/44), además de S / M / L
  - Zapatillas: EU 40–42.5 / US 7.5–9 / 25.5–27 cm
  - Fallback seguro: Talla Única o tallas no reconocibles se dejan pasar avisando.
"""

import re

ONE_SIZE_TOKENS = {
    "TU",
    "U",
    "OS",
    "UNICA",
    "ÚNICA",
    "TALLA UNICA",
    "TALLA ÚNICA",
    "ONE SIZE",
}

TOP_TARGET_TOKENS = {"S", "M", "L", "SMALL", "MEDIUM", "LARGE", "S/M", "S-M", "M/L", "M-L", "CH", "MED", "GDE"}
LETTER_SIZE_RE = re.compile(
    r"^(?:XXS|XS|S|M|L|XL|XXL|XXXL|2XL|3XL|4XL|SMALL|MEDIUM|LARGE|S/M|S-M|M/L|M-L|L/XL|CH|MED|GDE|XG|EG)$"
)

PANTS_KEYWORDS = (
    "jean",
    "pantal",
    "jogger",
    "cargo",
    "bermuda",
    "short",
    "chino",
    "trouser",
    "buzo",
)

TARGET_WAIST = {30, 31, 32, 33, 34}
TARGET_WAIST_EU = {40, 42, 44}

# 40/30/30 or 42/32/32 (EU/US/Largo)
TRIPLE_SLASH_RE = re.compile(r"^(\d{2})\s*/\s*(\d{2})\s*/\s*(\d{2})$")
# 30x32, 32x30, 30/32, W30, W32 L32
WAIST_COMPOUND_RE = re.compile(r"^(?:W\s*)?(\d{2})(?:\s*[X/\-]\s*L?\s*\d{2}|\s+L\s*\d{2})?$", re.IGNORECASE)
PURE_INT_RE = re.compile(r"^(\d{2})$")

# Shoe parsing: optional scale prefix/suffix + number (supports comma decimals and fractions like 7 1/2, 40 2/3)
SHOE_SCALE_RE = re.compile(
    r"^(?:(?P<pre>EU|EUR|US|USA|CM|JP|UK)\s*)?(?P<num>\d{1,2}(?:[.,]\d+)?(?:\s+\d/\d)?)(?:\s*(?P<post>EU|EUR|US|USA|CM|JP|UK|M|W))?$",
    re.IGNORECASE,
)


def _dedupe_clean(raw_sizes: list[str]) -> list[str]:
    seen = set()
    cleaned = []
    for s in raw_sizes:
        if s is None:
            continue
        txt = re.sub(r"\s+", " ", str(s).strip())
        if not txt:
            continue
        key = txt.upper()
        if key not in seen:
            seen.add(key)
            cleaned.append(txt)
    return cleaned


def _parse_number_with_fraction(num_str: str) -> float | None:
    num_str = num_str.strip().replace(",", ".")
    parts = num_str.split()
    try:
        if len(parts) == 2 and "/" in parts[1]:
            whole = float(parts[0])
            num, den = parts[1].split("/", 1)
            return whole + (float(num) / float(den))
        return float(num_str)
    except (ValueError, ZeroDivisionError):
        return None


def _looks_like_numeric_clothing_size(s: str) -> bool:
    u = s.upper().strip()
    if TRIPLE_SLASH_RE.match(u):
        return True
    if re.match(r"^W\s*\d{2}", u):
        return True
    if re.match(r"^\d{2}\s*[X/]\s*\d{2}$", u):
        return True
    m = PURE_INT_RE.match(u)
    if m and 26 <= int(m.group(1)) <= 48:
        return True
    return False


def _filter_clothing(clean_sizes: list[str], product_name: str) -> tuple[bool, list[str], bool]:
    name_low = (product_name or "").lower()
    is_pants = any(kw in name_low for kw in PANTS_KEYWORDS) or any(
        _looks_like_numeric_clothing_size(s) for s in clean_sizes
    )

    if not is_pants:
        matched = []
        parseable = False
        for s in clean_sizes:
            u = s.upper().strip()
            if u in TOP_TARGET_TOKENS:
                matched.append(s)
                parseable = True
            elif LETTER_SIZE_RE.match(u):
                parseable = True
        if matched:
            return True, matched, False
        if parseable:
            return False, [], False
        return True, clean_sizes[:6], True

    # Detectar si las tallas enteras puras están en escala EU (>= 36, ej. 38, 40, 42, 44)
    pure_ints = []
    for s in clean_sizes:
        m = PURE_INT_RE.match(s.strip())
        if m:
            val = int(m.group(1))
            if 26 <= val <= 48:
                pure_ints.append(val)
    use_eu_scale = bool(pure_ints) and all(v >= 36 for v in pure_ints)

    matched = []
    parseable = False
    for s in clean_sizes:
        u = s.upper().strip()

        # Joggers / shorts con tallas en letra (S, M, L...)
        if u in TOP_TARGET_TOKENS:
            matched.append(s)
            parseable = True
            continue
        if LETTER_SIZE_RE.match(u):
            parseable = True
            continue

        # Formato triple EU/US/Largo: 40/30/30, 42/32/32
        m_triple = TRIPLE_SLASH_RE.match(u)
        if m_triple:
            parseable = True
            us_waist = int(m_triple.group(2))
            if us_waist in TARGET_WAIST:
                matched.append(s)
            continue

        # Formato compuesto WxL / W/L / W30 / entero puro
        m_comp = WAIST_COMPOUND_RE.match(u)
        if m_comp:
            waist = int(m_comp.group(1))
            if 26 <= waist <= 48:
                parseable = True
                has_explicit_w_or_l = ("W" in u) or ("X" in u) or ("/" in u) or ("L" in u)
                if has_explicit_w_or_l:
                    if waist in TARGET_WAIST:
                        matched.append(s)
                else:
                    target_set = TARGET_WAIST_EU if use_eu_scale else TARGET_WAIST
                    if waist in target_set:
                        matched.append(s)

    if matched:
        return True, matched, False
    if parseable:
        return False, [], False
    return True, clean_sizes[:6], True


def _filter_shoes(clean_sizes: list[str]) -> tuple[bool, list[str], bool]:
    matched = []
    parseable = False
    for s in clean_sizes:
        u = s.upper().strip()
        m = SHOE_SCALE_RE.match(u)
        if not m:
            continue
        val = _parse_number_with_fraction(m.group("num"))
        if val is None:
            continue
        scale = (m.group("pre") or m.group("post") or "").upper()
        if scale == "EUR":
            scale = "EU"
        elif scale == "USA":
            scale = "US"

        if scale in ("CM", "JP"):
            parseable = True
            if 25.5 <= val <= 27.0:
                matched.append(s)
        elif scale == "US":
            parseable = True
            if 7.5 <= val <= 9.0:
                matched.append(s)
        elif scale == "EU":
            parseable = True
            if 40.0 <= val <= 42.5:
                matched.append(s)
        elif scale == "UK":
            # No filtramos UK de forma ambigua
            continue
        else:
            # Sin prefijo: inferir por rango numérico
            if 22.0 <= val <= 32.0:
                parseable = True
                if 25.5 <= val <= 27.0:
                    matched.append(s)
            elif 5.0 <= val <= 15.0:
                parseable = True
                if 7.5 <= val <= 9.0:
                    matched.append(s)
            elif 34.0 <= val <= 48.0:
                parseable = True
                if 40.0 <= val <= 42.5:
                    matched.append(s)

    if matched:
        return True, matched, False
    if parseable:
        return False, [], False
    return True, clean_sizes[:6], True


def filter_matching_sizes(
    raw_sizes: list[str],
    size_category: str | None,
    product_name: str = "",
) -> tuple[bool, list[str], bool]:
    """
    Filtra una lista de tallas con stock según la categoría.
    Retorna: (matches, display_sizes, is_fallback)
    """
    if not size_category:
        return True, [], False

    clean_sizes = _dedupe_clean(raw_sizes)
    if not clean_sizes:
        return True, ["Talla sin confirmar"], True

    for s in clean_sizes:
        if s.upper() in ONE_SIZE_TOKENS:
            return True, [s], True

    if size_category == "clothing":
        return _filter_clothing(clean_sizes, product_name)
    if size_category == "shoes":
        return _filter_shoes(clean_sizes)

    return True, clean_sizes[:6], True
