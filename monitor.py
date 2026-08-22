"""
Monitor de descuentos Falabella Perú
--------------------------------------
Escanea un conjunto de categorías de falabella.com.pe, filtradas por
"Vendido por Falabella" (facet f.derived.variant.sellerId=FALABELLA),
extrae los productos según el porcentaje de descuento mínimo de cada categoría,
y notifica a Discord (vía webhooks globales, por canal específico o canal FLASH >= 70%).

Soporta:
  1. Re-notificación si un producto ya visto BAJA aún más de precio.
  2. Canal dedicado FLASH para súper ofertas (>= 70% descuento).
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# CONFIGURACIÓN
# ---------------------------------------------------------------------------

ENV_FILE = Path(__file__).parent / ".env"
if ENV_FILE.exists():
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

DEFAULT_MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT", "60"))
GLOBAL_DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

# Webhook y porcentaje para súper ofertas flash
FLASH_MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT_FLASH", "70"))
GLOBAL_DISCORD_WEBHOOK_FLASH = os.environ.get("DISCORD_WEBHOOK_FLASH", "").strip()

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

# Ubicación por UBIGEO (ej. 150801 para Huacho, 150101 para Lima)
POLITICAL_ID = os.environ.get("POLITICAL_ID", "").strip()
ONLY_AVAILABLE_LOCAL = os.environ.get("ONLY_AVAILABLE_LOCAL", "false").lower() in ("true", "1", "yes")

SELLER_FACET = "f.derived.variant.sellerId=FALABELLA&facetSelected=true"
if ONLY_AVAILABLE_LOCAL:
    SELLER_FACET += "&f.shipping.hd_next_day_politicalId=yes"
    if POLITICAL_ID:
        SELLER_FACET += f"&politicalId={POLITICAL_ID}"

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
    env_name = source.get("webhook_env", "")
    specific_webhook = os.environ.get(env_name, "").strip() if env_name else ""
    return specific_webhook if specific_webhook else GLOBAL_DISCORD_WEBHOOK_URL.strip()


def clean_price_float(val: str | float | int | None) -> float:
    if val is None:
        return 0.0
    val_str = str(val).replace("S/", "").replace(" ", "").replace(",", "").strip()
    try:
        return float(val_str)
    except ValueError:
        return 0.0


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
            "id": str(item.get("productId") or item.get("skuId")),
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

def load_seen() -> dict[str, float]:
    """Carga seen.json. Soporta formato antiguo (lista de IDs) y nuevo (diccionario ID -> precio anterior)."""
    if SEEN_FILE.exists():
        try:
            data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return {str(item_id): 0.0 for item_id in data}
            elif isinstance(data, dict):
                return {str(k): clean_price_float(v) for k, v in data.items()}
        except Exception as e:
            print(f"[!] Error leyendo {SEEN_FILE}: {e}")
    return {}


def save_seen(seen: dict[str, float]) -> None:
    ordered = dict(sorted(seen.items(), key=lambda x: str(x[0])))
    SEEN_FILE.write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")


def check_price_change_or_new(product: dict, seen: dict[str, float]) -> bool:
    """
    Retorna True si el producto es totalmente nuevo o si su precio bajó aún más.
    """
    prod_id = str(product["id"])
    curr_price_num = clean_price_float(product.get("current_price"))

    if prod_id not in seen:
        product["is_price_drop"] = False
        return True

    old_price_num = seen[prod_id]
    # Si ya lo teníamos registrado y su precio actual bajó más
    if old_price_num > 0 and curr_price_num > 0 and curr_price_num < old_price_num:
        product["is_price_drop"] = True
        product["old_price"] = old_price_num
        return True

    return False


# ---------------------------------------------------------------------------
# DISCORD
# ---------------------------------------------------------------------------

def send_to_discord(products: list[dict], webhook_url: str, is_flash: bool = False) -> None:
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
            
            if p.get("is_price_drop"):
                price_line += f"  *(📉 ¡Bajó de S/ {p['old_price']}!)*"

            if is_flash:
                title_prefix = "⚡ [FLASH] "
                embed_color = 0xFFD700  # Amarillo / Dorado Flash

                footer_text = f"{p['category']} · Oferta Flash >= {FLASH_MIN_DISCOUNT}%"
            else:
                title_prefix = ""
                embed_color = 0xEB0029  # Rojo Falabella
                footer_text = p['category']

            embed = {
                "title": f"{title_prefix}{p['name']}"[:250],
                "url": p["url"],
                "description": f"**-{p['discount']}%**  ·  {price_line}\n{p['brand']}  ·  *{footer_text}*",
                "color": embed_color,
            }
            if p["image"]:
                embed["thumbnail"] = {"url": p["image"]}
            embeds.append(embed)

        resp = requests.post(webhook_url, json={"embeds": embeds}, timeout=15)
        if resp.status_code >= 300:
            print(f"[!] Error enviando a Discord ({webhook_url[:35]}...): {resp.status_code} {resp.text}")
        time.sleep(1)


def check_pdp_has_stock(url: str) -> bool:
    if not url:
        return True
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        m = NEXT_DATA_RE.search(resp.text)
        if not m:
            return True
        pdp_data = json.loads(m.group(1))
        pd = pdp_data.get("props", {}).get("pageProps", {}).get("productData", {})

        if pd.get("isOutOfStock") is True:
            return False

        variants = pd.get("variants", [])
        if not variants:
            return True

        active_vars = [
            v for v in variants
            if v.get("isOnlineSellableVisible") or v.get("isHDVisible") or v.get("isCCVisible")
        ]
        return len(active_vars) > 0
    except Exception:
        return True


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
    unique_products = list({str(p["id"]): p for p in all_found if p["id"]}.values())
    
    # Filtrar solo productos nuevos o que bajaron aún más de precio
    candidate_products = [p for p in unique_products if check_price_change_or_new(p, seen)]

    notify_products = []
    if candidate_products:
        print(f"[*] Verificando disponibilidad de stock para {len(candidate_products)} productos candidatos...")
        for p in candidate_products:
            if check_pdp_has_stock(p["url"]):
                notify_products.append(p)
            else:
                print(f"    [X] Descartado (sin stock): {p['name']} (S/{p['current_price']})")

    print(f"\n[*] Total encontrados: {len(unique_products)} | A notificar (con stock confirmado): {len(notify_products)}")

    if notify_products:
        # 1. Enviar al canal Flash (>= 70% desc.) si está configurado
        if GLOBAL_DISCORD_WEBHOOK_FLASH:
            flash_products = [p for p in notify_products if p["discount"] >= FLASH_MIN_DISCOUNT]
            if flash_products:
                print(f"[*] [FLASH] Enviando {len(flash_products)} super ofertas (>= {FLASH_MIN_DISCOUNT}%) al canal FLASH...")
                send_to_discord(flash_products, GLOBAL_DISCORD_WEBHOOK_FLASH, is_flash=True)

        # 2. Agrupar y enviar por webhook de categoría (o global)
        by_webhook = {}
        for p in notify_products:
            w_url = p.get("webhook_url", "")
            by_webhook.setdefault(w_url, []).append(p)

        for w_url, prods in by_webhook.items():
            cat_sample = prods[0]['category'] if prods else ''
            print(f"[*] Enviando {len(prods)} productos ({cat_sample}) a Discord...")
            send_to_discord(prods, w_url)

        # 3. Actualizar seen.json con los precios registrados
        for p in notify_products:
            prod_id = str(p["id"])
            seen[prod_id] = clean_price_float(p.get("current_price"))

        save_seen(seen)
    else:
        print("[*] Nada nuevo que notificar.")


if __name__ == "__main__":
    sys.exit(main())
