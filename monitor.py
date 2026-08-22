"""
Monitor de descuentos Falabella Perú
--------------------------------------
Escanea un conjunto de categorías de falabella.com.pe, filtradas por
"Vendido por Falabella" (facet f.derived.variant.sellerId=FALABELLA —
un filtro real de backend, no cosmético), extrae los productos con
>= MIN_DISCOUNT % de descuento, y notifica por Discord (webhook) solo
los que no se hayan notificado antes.

Por qué el facet de vendedor: no existe un facet de "% descuento" real
en Falabella Perú (a diferencia de Colombia), así que no hay forma de
pedirle al backend "solo dame lo de 60%+". El facet de vendedor sí es
real y reduce el volumen ~85-90% (ej. Moda Hombre pasa de 12,952 a
1,717 productos), dejándolo manejable para escanear cada hora.

Cómo funciona:
  1. Pide el HTML de cada categoría fuente (con el facet ya aplicado
     en la URL), sin login ni cookies de sesión — el catálogo público
     no las requiere.
  2. Extrae el bloque <script id="__NEXT_DATA__"> embebido en el HTML
     (Next.js renderiza los productos server-side, así que vienen ahí
     directo, sin necesidad de un navegador headless — confirmado en
     pruebas reales, sin bloqueos de Cloudflare).
  3. Filtra por discountBadge >= MIN_DISCOUNT.
  4. Compara contra seen.json (productos ya notificados) para no
     repetir alertas cada hora por el mismo producto.
  5. Manda los nuevos a Discord vía webhook.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# CONFIGURACIÓN
# ---------------------------------------------------------------------------

MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT", "60"))

DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# Categorías a escanear, SIN el facet en la URL — se agrega solo
# (ver SELLER_FACET). Cada fuente puede traer un "extra_facet" opcional
# para filtros adicionales específicos de esa categoría (ej. rango de
# precio) — se combina con el facet de vendedor automáticamente.
# Filtro de precio reusable: excluye lo más caro (solo "Hasta S/50",
# "S/50-S/100" y "S/100-S/250"). Se usa en las categorías donde interesa
# acotar por precio además de por vendedor.
PRICE_UNDER_250 = "f.range.derived.price.search=HASTA+S%2F+50%3A%3AS%2F+100+-+S%2F+250%3A%3AS%2F+50+-+S%2F+100"

SOURCES = [
    {
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat4100481/Moda-Hombre",
        "extra_facet": PRICE_UNDER_250,
    },
    {
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat6630531/Zapatillas-Hombre",
        "extra_facet": PRICE_UNDER_250,
    },
    {"url": "https://www.falabella.com.pe/falabella-pe/category/CATG15605/Smartphones"},
    {"url": "https://www.falabella.com.pe/falabella-pe/category/cat6370521/Linea-blanca"},
    {"url": "https://www.falabella.com.pe/falabella-pe/category/cat210477/TV-Televisores"},
]

# Facet real de backend: solo productos vendidos directamente por
# Falabella (no marketplace). Se agrega automáticamente a cada URL
# de SOURCES.
SELLER_FACET = "f.derived.variant.sellerId=FALABELLA&facetSelected=true"

# Límite de páginas por fuente, por seguridad (evita que una fuente
# gigante haga que el script tarde horas o dispare el anti-bot).
# Las categorías actuales tienen ~36 páginas con el facet de vendedor;
# 60 deja margen sin arriesgarse a escanear algo descontrolado.
MAX_PAGES_PER_SOURCE = 60

SEEN_FILE = Path(__file__).parent / "seen.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "Sec-Ch-Ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

REQUEST_DELAY_SECONDS = 2  # pausa entre requests, para no parecer bot agresivo

NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
    re.DOTALL,
)


# ---------------------------------------------------------------------------
# SCRAPING
# ---------------------------------------------------------------------------

def fetch_page(url: str, page: int, extra_facet: str | None = None) -> dict | None:
    """Pide una página (con el facet de vendedor + extras ya aplicados) y
    devuelve el pageProps del __NEXT_DATA__, o None si falla."""
    facets = SELLER_FACET
    if extra_facet:
        facets += f"&{extra_facet}"

    sep = "&" if "?" in url else "?"
    full_url = f"{url}{sep}{facets}"
    if page > 1:
        full_url += f"&page={page}"

    try:
        resp = requests.get(full_url, headers=HEADERS, timeout=20)
    except requests.RequestException as e:
        print(f"  [!] Error de red en {full_url}: {e}")
        return None

    if resp.status_code == 403:
        print(f"  [!] 403 Forbidden en {full_url} — posible bloqueo anti-bot (Cloudflare).")
        return None
    if resp.status_code != 200:
        print(f"  [!] HTTP {resp.status_code} en {full_url}")
        return None

    match = NEXT_DATA_RE.search(resp.text)
    if not match:
        print(f"  [!] No se encontró __NEXT_DATA__ en {full_url}")
        return None

    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as e:
        print(f"  [!] JSON inválido en {full_url}: {e}")
        return None

    return data.get("props", {}).get("pageProps", {})


def parse_discount(label: str) -> int:
    """'-37%' -> 37"""
    digits = re.sub(r"[^\d]", "", label or "")
    return int(digits) if digits else 0


def extract_products(page_props: dict) -> list[dict]:
    """Convierte los 'results' crudos en una lista simplificada de productos."""
    products = []
    for item in page_props.get("results", []):
        badge = item.get("discountBadge") or {}
        discount = parse_discount(badge.get("label", ""))
        if discount < MIN_DISCOUNT:
            continue

        prices = item.get("prices", [])
        current_price = next((p["price"][0] for p in prices if not p.get("crossed")), None)
        original_price = next((p["price"][0] for p in prices if p.get("crossed")), None)

        products.append({
            "id": item.get("productId") or item.get("skuId"),
            "name": item.get("displayName", "(sin nombre)"),
            "brand": item.get("brand", ""),
            "discount": discount,
            "current_price": current_price,
            "original_price": original_price,
            "url": item.get("url", ""),
            "image": (item.get("mediaUrls") or [None])[0],
        })
    return products


def scan_source(base_url: str, extra_facet: str | None = None) -> list[dict]:
    print(f"[*] Escaneando: {base_url}")
    all_products = []
    page = 1
    total_pages = None

    while page <= MAX_PAGES_PER_SOURCE:
        page_props = fetch_page(base_url, page, extra_facet)
        if page_props is None:
            break

        if total_pages is None:
            pagination = page_props.get("pagination", {})
            count = pagination.get("count", 0)
            per_page = pagination.get("perPage", 48) or 48
            total_pages = max(1, -(-count // per_page))  # ceil division
            print(f"    -> {count} productos totales, {total_pages} páginas")

        found = extract_products(page_props)
        all_products.extend(found)
        print(f"    página {page}/{total_pages}: {len(found)} con >= {MIN_DISCOUNT}% descuento")

        if page >= total_pages:
            break
        page += 1
        time.sleep(REQUEST_DELAY_SECONDS)

    return all_products


# ---------------------------------------------------------------------------
# ESTADO (para no repetir notificaciones)
# ---------------------------------------------------------------------------

def load_seen() -> set:
    if SEEN_FILE.exists():
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    return set()


def save_seen(seen: set) -> None:
    SEEN_FILE.write_text(json.dumps(sorted(seen), ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# DISCORD
# ---------------------------------------------------------------------------

def send_to_discord(products: list[dict]) -> None:
    if not DISCORD_WEBHOOK_URL:
        print("[!] DISCORD_WEBHOOK_URL no configurado — no se envía nada, solo se imprime.")
        for p in products:
            print(f"    - {p['name']} (-{p['discount']}%) {p['url']}")
        return

    # Discord permite hasta 10 embeds por mensaje.
    for i in range(0, len(products), 10):
        batch = products[i:i + 10]
        embeds = []
        for p in batch:
            price_line = f"S/ {p['current_price']}"
            if p["original_price"]:
                price_line += f" ~~S/ {p['original_price']}~~"
            embed = {
                "title": p["name"][:250],
                "url": p["url"],
                "description": f"**-{p['discount']}%**  ·  {price_line}\n{p['brand']}",
                "color": 0xEB0029,
            }
            if p["image"]:
                embed["thumbnail"] = {"url": p["image"]}
            embeds.append(embed)

        resp = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": embeds}, timeout=15)
        if resp.status_code >= 300:
            print(f"[!] Error mandando a Discord: {resp.status_code} {resp.text}")
        time.sleep(1)  # rate limit de Discord


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    seen = load_seen()
    all_found = []

    for source in SOURCES:
        all_found.extend(scan_source(source["url"], source.get("extra_facet")))
        time.sleep(REQUEST_DELAY_SECONDS)

    # dedupe dentro de esta misma corrida (un producto puede aparecer en 2 fuentes)
    unique = {p["id"]: p for p in all_found if p["id"]}.values()

    new_products = [p for p in unique if p["id"] not in seen]

    print(f"\n[*] Total con >= {MIN_DISCOUNT}%: {len(unique)} | Nuevos (no notificados antes): {len(new_products)}")

    if new_products:
        send_to_discord(new_products)
        seen.update(p["id"] for p in new_products)
        save_seen(seen)
    else:
        print("[*] Nada nuevo que notificar.")


if __name__ == "__main__":
    sys.exit(main())
