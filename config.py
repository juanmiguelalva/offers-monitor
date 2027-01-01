"""
Configuración central del monitor de descuentos multitienda (Perú).
"""

import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).parent
ENV_FILE = BASE_DIR / ".env"

if ENV_FILE.exists():
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

# Rutas de estado y caché
SEEN_FILE = BASE_DIR / "seen.json"
CACHE_DIR = BASE_DIR / ".cache"
OOS_CACHE_FILE = CACHE_DIR / "oos_cache.json"

# Parámetros de ejecución
MAX_PAGES_PER_SOURCE = 60
MAX_WORKERS = 4
SEEN_TTL_SECONDS = 7 * 86400       # 7 días sin aparecer -> expira
OOS_CACHE_TTL_SECONDS = 2 * 3600   # 2 horas en caché sin stock
PRICE_DROP_RATIO = 0.95            # Re-notificar si baja >= 5%

# Discord
GLOBAL_DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
FLASH_MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT_FLASH", "70"))
GLOBAL_DISCORD_WEBHOOK_FLASH = os.environ.get("DISCORD_WEBHOOK_FLASH", "").strip()
FLASH_MENTION = os.environ.get("FLASH_MENTION", "@here").strip()

STORE_COLORS = {
    "Falabella": 0xEB0029,
    "Sodimac": 0x0056A6,
    "Tottus": 0x43B02A,
    "Oechsle": 0xE6007E,
    "PlazaVea": 0xE30613,
    "Promart": 0xFF6B00,
    "Coolbox": 0x00A8E8,
    "Estilos": 0xC8102E,
    "Metro": 0xFFCC00,
    "Wong": 0xD50000,
}

# Umbrales de descuento por categoría
MIN_MODA = int(os.environ.get("MIN_DISCOUNT_MODA", "60"))
MIN_ZAPATILLAS = int(os.environ.get("MIN_DISCOUNT_ZAPATILLAS", "60"))
MIN_SMARTPHONES = int(os.environ.get("MIN_DISCOUNT_SMARTPHONES", "40"))
MIN_LINEA_BLANCA = int(os.environ.get("MIN_DISCOUNT_LINEA_BLANCA", "40"))
MIN_TV = int(os.environ.get("MIN_DISCOUNT_TV", "40"))
MIN_LAPTOPS = int(os.environ.get("MIN_DISCOUNT_LAPTOPS", "40"))
MIN_HOGAR = int(os.environ.get("MIN_DISCOUNT_HOGAR", "50"))

# Ubicación opcional (ej. 150801 Huacho, 150101 Lima)
POLITICAL_ID = os.environ.get("POLITICAL_ID", "").strip()
ONLY_AVAILABLE_LOCAL = os.environ.get("ONLY_AVAILABLE_LOCAL", "false").lower() in ("true", "1", "yes")

SELLER_FACET_FALABELLA_ONLY = "f.derived.variant.sellerId=FALABELLA&facetSelected=true"
SELLER_FACET_MULTI = "f.derived.variant.sellerId=FALABELLA%3A%3ASODIMAC%3A%3ATOTTUS&facetSelected=true"

if ONLY_AVAILABLE_LOCAL:
    _local_suffix = "&f.shipping.hd_next_day_politicalId=yes"
    if POLITICAL_ID:
        _local_suffix += f"&politicalId={POLITICAL_ID}"
    SELLER_FACET_FALABELLA_ONLY += _local_suffix
    SELLER_FACET_MULTI += _local_suffix

PRICE_UNDER_250 = "f.range.derived.price.search=HASTA+S%2F+50%3A%3AS%2F+100+-+S%2F+250%3A%3AS%2F+50+-+S%2F+100"

SOURCES = [
    # --- Ecosistema Falabella (Falabella, Sodimac, Tottus) ---
    {
        "name": "Moda Hombre",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat4100481/Moda-Hombre",
        "seller_facet": SELLER_FACET_FALABELLA_ONLY,
        "min_discount": MIN_MODA,
        "webhook_env": "DISCORD_WEBHOOK_MODA_HOMBRE",
        "size_category": "clothing",
    },
    {
        "name": "Zapatillas Hombre",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat6630531/Zapatillas-Hombre",
        "extra_facet": PRICE_UNDER_250,
        "seller_facet": SELLER_FACET_FALABELLA_ONLY,
        "min_discount": MIN_ZAPATILLAS,
        "webhook_env": "DISCORD_WEBHOOK_ZAPATILLAS",
        "size_category": "shoes",
    },
    {
        "name": "Smartphones",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/CATG15605/Smartphones",
        "seller_facet": SELLER_FACET_MULTI,
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "Línea Blanca",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat6370521/Linea-blanca",
        "seller_facet": SELLER_FACET_MULTI,
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat210477/TV-Televisores",
        "seller_facet": SELLER_FACET_MULTI,
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/cat40712/Laptops",
        "seller_facet": SELLER_FACET_MULTI,
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "falabella",
        "store_group": "falabella",
        "url": "https://www.falabella.com.pe/falabella-pe/category/CATG11951/Muebles-y-Organizacion",
        "seller_facet": SELLER_FACET_MULTI,
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
        "max_pages": 30,
    },
    # --- Oechsle (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Moda Hombre",
        "store_engine": "vtex",
        "store_group": "oechsle",
        "store_name": "Oechsle",
        "store_slug": "oechsle",
        "base_url": "https://www.oechsle.pe",
        "vtex_category": "/504/506/",
        "min_discount": MIN_MODA,
        "webhook_env": "DISCORD_WEBHOOK_MODA_HOMBRE",
        "size_category": "clothing",
    },
    {
        "name": "Zapatillas Hombre",
        "store_engine": "vtex",
        "store_group": "oechsle",
        "store_name": "Oechsle",
        "store_slug": "oechsle",
        "base_url": "https://www.oechsle.pe",
        "vtex_category": "/1223006/1222300/",
        "max_price": 250,
        "min_discount": MIN_ZAPATILLAS,
        "webhook_env": "DISCORD_WEBHOOK_ZAPATILLAS",
        "size_category": "shoes",
    },
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "oechsle",
        "store_name": "Oechsle",
        "store_slug": "oechsle",
        "base_url": "https://www.oechsle.pe",
        "vtex_category": "/160/170/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "oechsle",
        "store_name": "Oechsle",
        "store_slug": "oechsle",
        "base_url": "https://www.oechsle.pe",
        "vtex_category": "/160/171/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "oechsle",
        "store_name": "Oechsle",
        "store_slug": "oechsle",
        "base_url": "https://www.oechsle.pe",
        "vtex_category": "/160/168/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    # --- PlazaVea (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "plazavea",
        "store_name": "PlazaVea",
        "store_slug": "plazavea",
        "base_url": "https://www.plazavea.com.pe",
        "vtex_category": "/678/686/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "plazavea",
        "store_name": "PlazaVea",
        "store_slug": "plazavea",
        "base_url": "https://www.plazavea.com.pe",
        "vtex_category": "/678/687/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Línea Blanca",
        "store_engine": "vtex",
        "store_group": "plazavea",
        "store_name": "PlazaVea",
        "store_slug": "plazavea",
        "base_url": "https://www.plazavea.com.pe",
        "vtex_category": "/679/",
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "plazavea",
        "store_name": "PlazaVea",
        "store_slug": "plazavea",
        "base_url": "https://www.plazavea.com.pe",
        "vtex_category": "/678/683/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    # --- Promart (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Línea Blanca",
        "store_engine": "vtex",
        "store_group": "promart",
        "store_name": "Promart",
        "store_slug": "promart",
        "base_url": "https://www.promart.pe",
        "vtex_category": "/599/",
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "promart",
        "store_name": "Promart",
        "store_slug": "promart",
        "base_url": "https://www.promart.pe",
        "vtex_category": "/804/806/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "vtex",
        "store_group": "promart",
        "store_name": "Promart",
        "store_slug": "promart",
        "base_url": "https://www.promart.pe",
        "vtex_category": "/890/",
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
    },
    # --- Coolbox (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "coolbox",
        "store_name": "Coolbox",
        "store_slug": "coolbox",
        "base_url": "https://www.coolbox.pe",
        "vtex_category": "/20/21/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "coolbox",
        "store_name": "Coolbox",
        "store_slug": "coolbox",
        "base_url": "https://www.coolbox.pe",
        "vtex_category": "/101/102/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "coolbox",
        "store_name": "Coolbox",
        "store_slug": "coolbox",
        "base_url": "https://www.coolbox.pe",
        "vtex_category": "/154/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "vtex",
        "store_group": "coolbox",
        "store_name": "Coolbox",
        "store_slug": "coolbox",
        "base_url": "https://www.coolbox.pe",
        "vtex_category": "/483/484/",
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
    },
    # --- Estilos (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Moda Hombre",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/500000000/502000000/",
        "min_discount": MIN_MODA,
        "webhook_env": "DISCORD_WEBHOOK_MODA_HOMBRE",
        "size_category": "clothing",
    },
    {
        "name": "Zapatillas Hombre",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/600000000/601000000/",
        "max_price": 250,
        "min_discount": MIN_ZAPATILLAS,
        "webhook_env": "DISCORD_WEBHOOK_ZAPATILLAS",
        "size_category": "shoes",
    },
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/100000000/101000000/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/100000000/103000000/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/100000000/102000000/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    {
        "name": "Línea Blanca",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/200000000/202000000/",
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "vtex",
        "store_group": "estilos",
        "store_name": "Estilos",
        "store_slug": "estilos",
        "base_url": "https://www.estilos.com.pe",
        "vtex_category": "/300000000/301000000/",
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
    },
    # --- Metro (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "metro",
        "store_name": "Metro",
        "store_slug": "metro",
        "base_url": "https://www.metro.pe",
        "vtex_category": "/1000144/1000230/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "metro",
        "store_name": "Metro",
        "store_slug": "metro",
        "base_url": "https://www.metro.pe",
        "vtex_category": "/1000144/1000098/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "metro",
        "store_name": "Metro",
        "store_slug": "metro",
        "base_url": "https://www.metro.pe",
        "vtex_category": "/1000144/1000025/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    {
        "name": "Línea Blanca",
        "store_engine": "vtex",
        "store_group": "metro",
        "store_name": "Metro",
        "store_slug": "metro",
        "base_url": "https://www.metro.pe",
        "vtex_category": "/1000003/",
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "vtex",
        "store_group": "metro",
        "store_name": "Metro",
        "store_slug": "metro",
        "base_url": "https://www.metro.pe",
        "vtex_category": "/1000131/1000187/",
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
    },
    # --- Wong (VTEX, vendedor oficial sellerId=1) ---
    {
        "name": "Smartphones",
        "store_engine": "vtex",
        "store_group": "wong",
        "store_name": "Wong",
        "store_slug": "wong",
        "base_url": "https://www.wong.pe",
        "vtex_category": "/1000144/1000230/",
        "min_discount": MIN_SMARTPHONES,
        "webhook_env": "DISCORD_WEBHOOK_SMARTPHONES",
        "size_category": None,
    },
    {
        "name": "TV / Televisores",
        "store_engine": "vtex",
        "store_group": "wong",
        "store_name": "Wong",
        "store_slug": "wong",
        "base_url": "https://www.wong.pe",
        "vtex_category": "/1000144/1000098/",
        "min_discount": MIN_TV,
        "webhook_env": "DISCORD_WEBHOOK_TV",
        "size_category": None,
    },
    {
        "name": "Laptops / Cómputo",
        "store_engine": "vtex",
        "store_group": "wong",
        "store_name": "Wong",
        "store_slug": "wong",
        "base_url": "https://www.wong.pe",
        "vtex_category": "/1000144/1000025/",
        "min_discount": MIN_LAPTOPS,
        "webhook_env": "DISCORD_WEBHOOK_LAPTOPS",
        "size_category": None,
    },
    {
        "name": "Línea Blanca",
        "store_engine": "vtex",
        "store_group": "wong",
        "store_name": "Wong",
        "store_slug": "wong",
        "base_url": "https://www.wong.pe",
        "vtex_category": "/1000003/",
        "min_discount": MIN_LINEA_BLANCA,
        "webhook_env": "DISCORD_WEBHOOK_LINEA_BLANCA",
        "size_category": None,
    },
    {
        "name": "Hogar / Muebles / Sillas",
        "store_engine": "vtex",
        "store_group": "wong",
        "store_name": "Wong",
        "store_slug": "wong",
        "base_url": "https://www.wong.pe",
        "vtex_category": "/1000131/1000187/",
        "min_discount": MIN_HOGAR,
        "webhook_env": "DISCORD_WEBHOOK_HOGAR",
        "size_category": None,
    },
]


# Filtros anti-accesorios por categoría (mantiene smartwatches/smartbands en Smartphones)
CATEGORY_FILTERS = {
    "Smartphones": {
        "min_price": 120,
        "exclude_keywords": (
            r"\bcase\b",
            "funda",
            "carcasa",
            "mica",
            "vidrio templado",
            "protector",
            "cable",
            "cargador",
            "adaptador",
            "soporte",
            "power bank",
            "powerbank",
            "batería externa",
            "bateria externa",
            "chip ",
            r"\besim\b",
            "correa",
        ),
    },
    "TV / Televisores": {
        "min_price": 300,
        "exclude_keywords": (
            "antena",
            "soporte",
            "control remoto",
            "cable hdmi",
            "convertidor",
            "brazo ",
        ),
    },
    "Laptops / Cómputo": {
        "min_price": 500,
        "exclude_keywords": (
            "funda",
            "mochila",
            "maletin",
            "maletín",
            "mouse",
            "teclado",
            "mousepad",
            "hub usb",
            "cargador",
            "soporte",
            "cooler",
        ),
    },
    "Hogar / Muebles / Sillas": {
        "min_price": 45,
        "exclude_keywords": (
            "porta papel",
            "portapapel",
            "gancho",
            "percha",
        ),
    },
}


def passes_category_filters(name: str, price_num: float, category_name: str) -> bool:
    rules = CATEGORY_FILTERS.get(category_name)
    if not rules:
        return True

    min_price = rules.get("min_price")
    if min_price is not None and price_num > 0 and price_num < min_price:
        return False

    name_low = (name or "").lower()
    for kw in rules.get("exclude_keywords", ()):
        if kw.startswith(r"\b") or kw.endswith(r"\b"):
            if re.search(kw, name_low):
                return False
        elif kw in name_low:
            return False

    return True


def get_webhook_for_source(source: dict) -> str:
    env_name = source.get("webhook_env", "")
    specific_webhook = os.environ.get(env_name, "").strip() if env_name else ""
    return specific_webhook if specific_webhook else GLOBAL_DISCORD_WEBHOOK_URL.strip()
