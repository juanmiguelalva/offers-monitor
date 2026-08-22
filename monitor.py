"""
Monitor de descuentos Falabella Perú
--------------------------------------
Escanea un conjunto de categorías de falabella.com.pe, filtradas por
"Vendido por Falabella" (facet f.derived.variant.sellerId=FALABELLA),
extrae los productos según el porcentaje de descuento mínimo de cada categoría,
y notifica a Discord (vía webhooks globales o por canal específico).

Categorías y descuentos configurados por defecto:
  - Moda Hombre (hasta S/250): >= 60%
  - Zapatillas Hombre (hasta S/250): >= 60%
  - Smartphones: >= 40%
  - Línea Blanca: >= 40%
  - TV / Televisores: >= 40%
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

# Cargar automáticamente el archivo .env local si existe
ENV_FILE = Path(__file__).parent / ".env"
if ENV_FILE.exists():
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

DEFAULT_MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT", "60"))
GLOBAL_DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

PRICE_UNDER_250 = "f.range.derived.price.search=HASTA+S%2F+50%3A%3AS%2F+100+-+S%2F+250%3A%3AS%2F+50+-+S%2F+100"

SOURCES = [
    {
        "name": "Moda Hombre",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat4100481/Moda-Hombre",
        "extra_facet": PRICE_UNDER_250,
        "min_discount": int(os.environ.get("MIN_DISCOUNT_MODA", "60")),
        "webhook_env": "DISCORD_WEBHOOK_MODA_HOMBRE",
    },
    {
        "name": "Zapatillas Hombre",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat6630531/Zapatillas-Hombre",
        "extra_facet": PRICE_UNDER_250,
        "min_discount": int(os.environ.get("MIN_DISCOUNT_ZAPATILLAS", "60")),
        "webhook_env": "DISCORD_WEBHOOK_ZAPATILLAS",
    },
    {
        "name": "Smartphones",
        "url": "https://www.falabella.com.pe/falabella-pe/category/CATG15605/Smartphones",
        "min_discount": int(os.environ.get("MIN_DISCOUNT_SMARTPHONES", "40")),
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
    },
    {
        "name": "Línea Blanca",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat6370521/Linea-blanca",
        "min_discount": int(os.environ.get("MIN_DISCOUNT_LINEA_BLANCA", "40")),
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
    },
    {
        "name": "TV / Televisores",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat210477/TV-Televisores",
        "min_discount": int(os.environ.get("MIN_DISCOUNT_TV", "40")),
        "webhook_env": "DISCORD_WEBHOOK_TV",
    },
]

SELLER_FACET = "f.derived.variant.sellerId=FALABELLA&facetSelected=true"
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

REQUEST_DELAY_SECONDS = 2

NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
    re.DOTALL,
)


def get_webhook_for_source(source: dict) -> str:
    """Devuelve el webhook específico de la categoría o el webhook global como fallback."""
    env_name = source.get("webhook_env", "")
    specific_webhook = os.environ.get(env_name, "").strip() if env_name else ""
    return specific_webhook if specific_webhook else GLOBAL_DISCORD_WEBHOOK_URL.strip()


# ---------------------------------------------------------------------------
# SCRAPING
# ---------------------------------------------------------------------------

def fetch_page(url: str, page: int, extra_facet: str | None = None) -> dict | None:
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
    digits = re.sub(r"[^\d]", "", label or "")
    return int(digits) if digits else 0


def extract_products(page_props: dict, min_discount: int, category_name: str, webhook_url: str) -> list[dict]:
    products = []
    for item in page_props.get("results", []):
        badge = item.get("discountBadge") or {}
        discount = parse_discount(badge.get("label", ""))
        if discount < min_discount:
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
            "category": category_name,
            "webhook_url": webhook_url,
        })
    return products


def scan_source(source: dict) -> list[dict]:
    base_url = source["url"]
    extra_facet = source.get("extra_facet")
    category_name = source["name"]
    min_discount = source["min_discount"]
    webhook_url = get_webhook_for_source(source)

    print(f"[*] Escaneando: {category_name} (mínimo {min_discount}% desc.)")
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
            total_pages = max(1, -(-count // per_page))
            print(f"    -> {count} productos totales, {total_pages} páginas")

        found = extract_products(page_props, min_discount, category_name, webhook_url)
        all_products.extend(found)
        print(f"    página {page}/{total_pages}: {len(found)} con >= {min_discount}% descuento")

        if page >= total_pages:
            break
        page += 1
        time.sleep(REQUEST_DELAY_SECONDS)

    return all_products


# ---------------------------------------------------------------------------
# ESTADO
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

def send_to_discord(products: list[dict], webhook_url: str) -> None:
    if not webhook_url:
        print(f"[!] Webhook no configurado para {products[0]['category'] if products else 'categoría'} — mostrando en consola:")
        for p in products:
            print(f"    - [{p['category']}] {p['name']} (-{p['discount']}%) {p['url']}")
        return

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
                "description": f"**-{p['discount']}%**  ·  {price_line}\n{p['brand']}  ·  *{p['category']}*",
                "color": 0xEB0029,
            }
            if p["image"]:
                embed["thumbnail"] = {"url": p["image"]}
            embeds.append(embed)

        resp = requests.post(webhook_url, json={"embeds": embeds}, timeout=15)
        if resp.status_code >= 300:
            print(f"[!] Error enviando a Discord ({webhook_url[:35]}...): {resp.status_code} {resp.text}")
        time.sleep(1)


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    seen = load_seen()
    all_found = []

    for source in SOURCES:
        all_found.extend(scan_source(source))
        time.sleep(REQUEST_DELAY_SECONDS)

    # dedupe por ID de producto dentro de esta misma corrida
    unique_products = list({p["id"]: p for p in all_found if p["id"]}.values())
    new_products = [p for p in unique_products if p["id"] not in seen]

    print(f"\n[*] Total encontrados: {len(unique_products)} | Nuevos a notificar: {len(new_products)}")

    if new_products:
        # Agrupar por webhook de destino
        by_webhook = {}
        for p in new_products:
            w_url = p.get("webhook_url", "")
            by_webhook.setdefault(w_url, []).append(p)

        for w_url, prods in by_webhook.items():
            cat_sample = prods[0]['category'] if prods else ''
            print(f"[*] Enviando {len(prods)} productos ({cat_sample}) a Discord...")
            send_to_discord(prods, w_url)

        seen.update(p["id"] for p in new_products)
        save_seen(seen)
    else:
        print("[*] Nada nuevo que notificar.")


if __name__ == "__main__":
    sys.exit(main())
