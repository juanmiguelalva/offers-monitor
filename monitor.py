"""
Monitor de descuentos Falabella Perú
--------------------------------------
Escanea un conjunto de categorías de falabella.com.pe, filtradas por
"Vendido por Falabella" (facet f.derived.variant.sellerId=FALABELLA),
extrae los productos según el porcentaje de descuento mínimo de cada categoría,
y notifica a Discord en streaming (apenas termina cada categoría).

Características:
  1. Escaneo concurrente con requests.Session por hilo y reintentos con backoff.
  2. Detección de precio CMR vs. Internet y cálculo real de descuento.
  3. Verificación concurrente de stock en PDP en 3 estados (in_stock / out_of_stock / unconfirmed)
     con caché de productos sin stock por 2 horas.
  4. Estado persistente en seen.json con TTL de 7 días y re-notificación si baja >= 5%.
  5. Canal dedicado FLASH (>= 70% descuento) con mención configurable (por defecto @here).
  6. Modos --dry-run (sin enviar a Discord ni guardar seen.json) y --loop (ejecución continua).
"""

import argparse
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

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

# Webhook, porcentaje y mención para súper ofertas flash
FLASH_MIN_DISCOUNT = int(os.environ.get("MIN_DISCOUNT_FLASH", "70"))
GLOBAL_DISCORD_WEBHOOK_FLASH = os.environ.get("DISCORD_WEBHOOK_FLASH", "").strip()
FLASH_MENTION = os.environ.get("FLASH_MENTION", "@here").strip()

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
MAX_WORKERS = 4
SEEN_TTL_SECONDS = 7 * 86400       # 7 días sin aparecer -> expira
OOS_CACHE_TTL_SECONDS = 2 * 3600   # 2 horas en caché sin stock
PRICE_DROP_RATIO = 0.95            # Re-notificar si baja >= 5%

SEEN_FILE = Path(__file__).parent / "seen.json"
CACHE_DIR = Path(__file__).parent / ".cache"
OOS_CACHE_FILE = CACHE_DIR / "oos_cache.json"
BASE_URL = "https://www.falabella.com.pe"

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

NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
    re.DOTALL,
)
PRICE_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")

_thread_local = threading.local()


def get_session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        session.headers.update(HEADERS)
        _thread_local.session = session
    return session


def get_webhook_for_source(source: dict) -> str:
    env_name = source.get("webhook_env", "")
    specific_webhook = os.environ.get(env_name, "").strip() if env_name else ""
    return specific_webhook if specific_webhook else GLOBAL_DISCORD_WEBHOOK_URL.strip()


def clean_price_float(val: str | float | int | None) -> float:
    """Extrae el primer precio numérico válido (soporta rangos como 'S/ 99.90 - S/ 129.90')."""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val) if val > 0 else 0.0
    match = PRICE_RE.search(str(val))
    if not match:
        return 0.0
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return 0.0


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    if url.startswith("/"):
        return f"{BASE_URL}{url}"
    return url


# ---------------------------------------------------------------------------
# SCRAPING
# ---------------------------------------------------------------------------

def fetch_page(url: str, page: int, extra_facet: str | None = None, retries: int = 2) -> dict | None:
    facets = SELLER_FACET
    if extra_facet:
        facets += f"&{extra_facet}"

    sep = "&" if "?" in url else "?"
    full_url = f"{url}{sep}{facets}"
    if page > 1:
        full_url += f"&page={page}"

    session = get_session()
    for attempt in range(retries + 1):
        try:
            resp = session.get(full_url, timeout=20)
        except requests.RequestException as e:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            print(f"  [!] Error de red en {full_url}: {e}")
            return None

        if resp.status_code == 403:
            print(f"  [!] 403 Forbidden en {full_url} — posible bloqueo anti-bot (Cloudflare).")
            return None

        if resp.status_code == 429 or resp.status_code >= 500:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            print(f"  [!] HTTP {resp.status_code} en {full_url} (tras {retries + 1} intentos)")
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

    return None


def _fetch_page_with_jitter(url: str, page: int, extra_facet: str | None = None) -> tuple[int, dict | None]:
    time.sleep(random.uniform(0.25, 0.5))
    return page, fetch_page(url, page, extra_facet)


def parse_discount(label: str) -> int:
    digits = re.sub(r"[^\d]", "", label or "")
    return int(digits) if digits else 0


def extract_products(page_props: dict, min_discount: int, category_name: str, webhook_url: str) -> list[dict]:
    products = []
    for item in page_props.get("results", []):
        badge = item.get("discountBadge") or {}
        badge_discount = parse_discount(badge.get("label", ""))

        prices = item.get("prices", []) or []
        cmr_price = None
        internet_price = None
        original_price = None

        for p in prices:
            price_list = p.get("price") or []
            if not price_list:
                continue
            val = price_list[0]
            if p.get("crossed") is True:
                if original_price is None:
                    original_price = val
            elif p.get("type") == "cmrPrice":
                if cmr_price is None:
                    cmr_price = val
            else:
                if internet_price is None:
                    internet_price = val

        cmr_num = clean_price_float(cmr_price)
        internet_num = clean_price_float(internet_price)
        original_num = clean_price_float(original_price)

        if cmr_num > 0 and internet_num > 0:
            if cmr_num < internet_num:
                current_price = cmr_price
                best_price_num = cmr_num
                is_cmr_only = True
            else:
                current_price = internet_price
                best_price_num = internet_num
                is_cmr_only = False
        elif cmr_num > 0:
            current_price = cmr_price
            best_price_num = cmr_num
            is_cmr_only = True
        elif internet_num > 0:
            current_price = internet_price
            best_price_num = internet_num
            is_cmr_only = False
        else:
            current_price = None
            best_price_num = 0.0
            is_cmr_only = False

        calc_discount = 0
        if original_num > best_price_num > 0:
            calc_discount = round((1 - best_price_num / original_num) * 100)

        discount = max(badge_discount, calc_discount)
        if discount < min_discount:
            continue

        prod_id = item.get("productId") or item.get("skuId")
        if not prod_id:
            continue

        products.append({
            "id": str(prod_id),
            "name": item.get("displayName", "(sin nombre)"),
            "brand": item.get("brand", ""),
            "discount": discount,
            "current_price": current_price,
            "current_price_num": best_price_num,
            "cmr_price": cmr_price,
            "internet_price": internet_price,
            "original_price": original_price,
            "is_cmr_only": is_cmr_only,
            "url": normalize_url(item.get("url", "")),
            "image": (item.get("mediaUrls") or [None])[0],
            "category": category_name,
            "webhook_url": webhook_url,
            "stock_unconfirmed": False,
        })
    return products


def scan_source(source: dict) -> list[dict]:
    base_url = source["url"]
    extra_facet = source.get("extra_facet")
    category_name = source["name"]
    min_discount = source["min_discount"]
    webhook_url = get_webhook_for_source(source)

    t0 = time.monotonic()
    print(f"[*] Escaneando: {category_name} (mínimo {min_discount}% desc.)")
    first_page = fetch_page(base_url, 1, extra_facet)
    if first_page is None:
        print(f"    [!] No se pudo obtener la página 1 de {category_name}")
        return []

    pagination = first_page.get("pagination", {})
    count = pagination.get("count", 0)
    per_page = pagination.get("perPage", 48) or 48
    total_pages = min(MAX_PAGES_PER_SOURCE, max(1, -(-count // per_page)))
    print(f"    -> {count} productos totales, {total_pages} páginas")

    all_products = extract_products(first_page, min_discount, category_name, webhook_url)
    failed_pages = 0

    if total_pages > 1:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [
                executor.submit(_fetch_page_with_jitter, base_url, p, extra_facet)
                for p in range(2, total_pages + 1)
            ]
            for fut in as_completed(futures):
                page_num, page_props = fut.result()
                if page_props is None:
                    failed_pages += 1
                    continue
                found = extract_products(page_props, min_discount, category_name, webhook_url)
                all_products.extend(found)

    elapsed = time.monotonic() - t0
    extra_msg = f", {failed_pages} páginas con error" if failed_pages else ""
    print(f"    <- {category_name}: {len(all_products)} ofertas >= {min_discount}% en {elapsed:.1f}s{extra_msg}")
    return all_products


# ---------------------------------------------------------------------------
# ESTADO
# ---------------------------------------------------------------------------

def load_state(now: int | None = None) -> dict:
    """
    Carga seen.json en el formato:
      {"products": {id: {"price": float, "last_seen": int, "last_notified": int}}}
    y carga oos_cache desde .cache/oos_cache.json (manteniendo migración si
    todavía viene dentro de seen.json o desde formatos legacy).
    """
    if now is None:
        now = int(time.time())
    day_ts = (now // 86400) * 86400
    state = {"products": {}, "oos_cache": {}}

    if SEEN_FILE.exists():
        try:
            data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[!] Error leyendo {SEEN_FILE}: {e}")
            data = None

        if isinstance(data, list):
            for item_id in data:
                state["products"][str(item_id)] = {
                    "price": 0.0,
                    "last_seen": day_ts,
                    "last_notified": now,
                }
        elif isinstance(data, dict):
            if "products" in data and isinstance(data["products"], dict):
                for k, v in data["products"].items():
                    if isinstance(v, dict):
                        state["products"][str(k)] = {
                            "price": clean_price_float(v.get("price")),
                            "last_seen": int(v.get("last_seen", day_ts)),
                            "last_notified": int(v.get("last_notified", now)),
                        }
                    else:
                        state["products"][str(k)] = {
                            "price": clean_price_float(v),
                            "last_seen": day_ts,
                            "last_notified": now,
                        }
                oos_raw = data.get("oos_cache", {})
                if isinstance(oos_raw, dict):
                    for k, ts in oos_raw.items():
                        try:
                            state["oos_cache"][str(k)] = int(ts)
                        except (ValueError, TypeError):
                            pass
            else:
                # Formato legacy: {id: price_float}
                for k, v in data.items():
                    state["products"][str(k)] = {
                        "price": clean_price_float(v),
                        "last_seen": day_ts,
                        "last_notified": now,
                    }

    if OOS_CACHE_FILE.exists():
        try:
            oos_disk = json.loads(OOS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(oos_disk, dict):
                for k, ts in oos_disk.items():
                    try:
                        pid = str(k)
                        ts_int = int(ts)
                        if ts_int > state["oos_cache"].get(pid, 0):
                            state["oos_cache"][pid] = ts_int
                    except (ValueError, TypeError):
                        pass
        except Exception as e:
            print(f"[!] Error leyendo {OOS_CACHE_FILE}: {e}")

    return state


def save_state(state: dict, now: int | None = None) -> None:
    """
    Purga entradas expiradas (products > 7d, oos_cache > 2h).
    Guarda oos_cache en .cache/oos_cache.json y actualiza seen.json solo si cambió.
    """
    if now is None:
        now = int(time.time())
    day_ts = (now // 86400) * 86400

    pruned_oos = {
        str(k): int(ts)
        for k, ts in sorted(state.get("oos_cache", {}).items(), key=lambda x: str(x[0]))
        if now - int(ts) <= OOS_CACHE_TTL_SECONDS
    }
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    OOS_CACHE_FILE.write_text(json.dumps(pruned_oos, ensure_ascii=False, indent=2), encoding="utf-8")

    pruned_products = {
        str(k): v
        for k, v in sorted(state.get("products", {}).items(), key=lambda x: str(x[0]))
        if day_ts - int(v.get("last_seen", 0)) <= SEEN_TTL_SECONDS
    }
    payload_text = json.dumps({"products": pruned_products}, ensure_ascii=False, indent=2)

    if SEEN_FILE.exists():
        try:
            if SEEN_FILE.read_text(encoding="utf-8") == payload_text:
                return
        except Exception:
            pass

    SEEN_FILE.write_text(payload_text, encoding="utf-8")


def should_notify(product: dict, state: dict, now: int) -> bool:
    """
    Retorna True si el producto es nuevo o si bajó >= 5% respecto al último precio notificado.
    Actualiza last_seen redondeado al día UTC para evitar commits innecesarios.
    """
    prod_id = str(product["id"])
    curr_price_num = product.get("current_price_num")
    if curr_price_num is None:
        curr_price_num = clean_price_float(product.get("current_price"))

    products = state["products"]
    if prod_id not in products:
        product["is_price_drop"] = False
        return True

    entry = products[prod_id]
    entry["last_seen"] = (now // 86400) * 86400
    old_price_num = clean_price_float(entry.get("price"))

    if old_price_num > 0 and curr_price_num > 0 and curr_price_num <= old_price_num * PRICE_DROP_RATIO:
        product["is_price_drop"] = True
        product["old_price"] = old_price_num
        return True

    return False


# ---------------------------------------------------------------------------
# STOCK PDP (3 ESTADOS)
# ---------------------------------------------------------------------------

def check_pdp_stock(url: str) -> str:
    """
    Verifica stock en la PDP.
    Retorna:
      - "in_stock": confirmado con stock
      - "out_of_stock": confirmado sin stock
      - "unconfirmed": error de red, 403/non-200, __NEXT_DATA__ ausente o JSON inválido
    """
    if not url:
        return "unconfirmed"
    time.sleep(random.uniform(0.25, 0.5))
    try:
        resp = get_session().get(url, timeout=12)
    except requests.RequestException:
        return "unconfirmed"

    if resp.status_code != 200:
        return "unconfirmed"

    m = NEXT_DATA_RE.search(resp.text)
    if not m:
        return "unconfirmed"

    try:
        pdp_data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return "unconfirmed"

    pd = pdp_data.get("props", {}).get("pageProps", {}).get("productData", {})
    if not isinstance(pd, dict) or not pd:
        return "unconfirmed"

    if pd.get("isOutOfStock") is True:
        return "out_of_stock"

    variants = pd.get("variants", [])
    if not variants:
        return "in_stock"

    active_vars = [
        v for v in variants
        if v.get("isOnlineSellableVisible") or v.get("isHDVisible") or v.get("isCCVisible")
    ]
    return "in_stock" if active_vars else "out_of_stock"


# ---------------------------------------------------------------------------
# DISCORD
# ---------------------------------------------------------------------------

def _build_embed(p: dict, is_flash: bool = False) -> dict:
    curr_str = p.get("current_price") or f"{p.get('current_price_num', 0):.2f}"
    if p.get("is_cmr_only"):
        price_line = f"💳 **Precio CMR: S/ {curr_str}**"
        if p.get("internet_price"):
            price_line += f" · Internet: S/ {p['internet_price']}"
        if p.get("original_price"):
            price_line += f" ~~S/ {p['original_price']}~~"
    else:
        price_line = f"**S/ {curr_str}**"
        if p.get("original_price"):
            price_line += f" ~~S/ {p['original_price']}~~"

    if p.get("is_price_drop"):
        price_line += f"  *(📉 Bajó de S/ {p['old_price']})*"

    if is_flash:
        title_prefix = "⚡ [FLASH] "
        embed_color = 0xFFD700
        footer_text = f"{p['category']} · Oferta Flash >= {FLASH_MIN_DISCOUNT}%"
    else:
        title_prefix = ""
        embed_color = 0xEB0029
        footer_text = p["category"]

    description = f"**-{p['discount']}%**  ·  {price_line}\n{p['brand']}  ·  *{footer_text}*"
    if p.get("stock_unconfirmed"):
        description += "\n⚠️ *Stock sin confirmar*"

    embed = {
        "title": f"{title_prefix}{p['name']}"[:250],
        "url": p["url"],
        "description": description,
        "color": embed_color,
    }
    if p.get("image"):
        embed["thumbnail"] = {"url": p["image"]}
    return embed


def _post_discord_batch(webhook_url: str, payload: dict, retries: int = 3) -> bool:
    for attempt in range(retries + 1):
        try:
            resp = requests.post(webhook_url, json=payload, timeout=15)
        except requests.RequestException as e:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            print(f"[!] Error de red enviando a Discord ({webhook_url[:35]}...): {e}")
            return False

        if resp.status_code == 429:
            retry_after = 2.0
            try:
                body = resp.json()
                retry_after = float(body.get("retry_after", retry_after))
            except Exception:
                hdr = resp.headers.get("Retry-After")
                if hdr:
                    try:
                        retry_after = float(hdr)
                    except ValueError:
                        pass
            if attempt < retries:
                time.sleep(retry_after + 0.5)
                continue
            print(f"[!] Discord 429 persistente tras {retries + 1} intentos.")
            return False

        if resp.status_code < 300:
            return True

        print(f"[!] Error enviando a Discord ({webhook_url[:35]}...): {resp.status_code} {resp.text}")
        return False

    return False


def send_to_discord(
    products: list[dict],
    webhook_url: str,
    is_flash: bool = False,
    dry_run: bool = False,
) -> list[dict]:
    """Envía productos en lotes de 10. Retorna la lista de productos entregados con éxito."""
    if not products:
        return []

    if dry_run:
        label = "FLASH" if is_flash else products[0]["category"]
        print(f"    [DRY-RUN] Se enviarían {len(products)} alertas a {label}:")
        for p in products:
            cmr_tag = " [CMR]" if p.get("is_cmr_only") else ""
            stock_tag = " [Stock sin confirmar]" if p.get("stock_unconfirmed") else ""
            drop_tag = f" [Bajó de S/ {p['old_price']}]" if p.get("is_price_drop") else ""
            print(
                f"      - -{p['discount']}% S/ {p['current_price']}{cmr_tag}{drop_tag}{stock_tag} "
                f"| {p['name']} | {p['url']}"
            )
        return list(products)

    if not webhook_url:
        print(f"[!] Webhook no configurado para {products[0]['category']} — mostrando en consola:")
        for p in products:
            print(f"    - [{p['category']}] {p['name']} (-{p['discount']}%) {p['url']}")
        return list(products)

    delivered = []
    for i in range(0, len(products), 10):
        batch = products[i:i + 10]
        payload = {"embeds": [_build_embed(p, is_flash=is_flash) for p in batch]}
        if is_flash and FLASH_MENTION and i == 0:
            payload["content"] = FLASH_MENTION
        if _post_discord_batch(webhook_url, payload):
            delivered.extend(batch)
        time.sleep(0.5)
    return delivered


# ---------------------------------------------------------------------------
# RUNNER
# ---------------------------------------------------------------------------

def run_once(dry_run: bool = False) -> None:
    run_start = time.monotonic()
    now = int(time.time())
    state = load_state(now)
    seen_this_run: set[str] = set()

    total_found = 0
    total_notified = 0
    total_oos = 0

    try:
        for source in SOURCES:
            found = scan_source(source)
            unique_cat = []
            for p in found:
                pid = str(p["id"])
                if pid in seen_this_run:
                    continue
                seen_this_run.add(pid)
                unique_cat.append(p)

            total_found += len(unique_cat)
            candidates = [p for p in unique_cat if should_notify(p, state, now)]
            if not candidates:
                if not dry_run:
                    save_state(state, now)
                continue

            # Omitir productos en caché sin stock (< 2h)
            to_check = []
            oos_cache = state["oos_cache"]
            for p in candidates:
                pid = str(p["id"])
                oos_ts = oos_cache.get(pid)
                if oos_ts and (now - oos_ts < OOS_CACHE_TTL_SECONDS):
                    total_oos += 1
                    continue
                to_check.append(p)

            notify_products = []
            if to_check:
                print(f"    [*] Verificando stock PDP para {len(to_check)} candidatos de {source['name']}...")
                with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                    future_map = {executor.submit(check_pdp_stock, p["url"]): p for p in to_check}
                    for fut in as_completed(future_map):
                        p = future_map[fut]
                        status = fut.result()
                        if status == "out_of_stock":
                            state["oos_cache"][str(p["id"])] = now
                            total_oos += 1
                            print(f"      [X] Sin stock confirmado: {p['name']} (S/ {p['current_price']})")
                        elif status == "unconfirmed":
                            p["stock_unconfirmed"] = True
                            notify_products.append(p)
                        else:
                            notify_products.append(p)

            if notify_products:
                flash_delivered_ids: set[str] = set()
                if GLOBAL_DISCORD_WEBHOOK_FLASH:
                    flash_products = [p for p in notify_products if p["discount"] >= FLASH_MIN_DISCOUNT]
                    if flash_products:
                        print(
                            f"    [*] [FLASH] Enviando {len(flash_products)} súper ofertas "
                            f"(>= {FLASH_MIN_DISCOUNT}%)..."
                        )
                        f_ok = send_to_discord(
                            flash_products,
                            GLOBAL_DISCORD_WEBHOOK_FLASH,
                            is_flash=True,
                            dry_run=dry_run,
                        )
                        flash_delivered_ids = {str(p["id"]) for p in f_ok}

                w_url = get_webhook_for_source(source)
                cat_ok = send_to_discord(notify_products, w_url, dry_run=dry_run)
                delivered_ids = {str(p["id"]) for p in cat_ok} | (
                    flash_delivered_ids if not w_url else set()
                )

                for p in notify_products:
                    pid = str(p["id"])
                    if pid in delivered_ids:
                        total_notified += 1
                        if not dry_run:
                            state["products"][pid] = {
                                "price": p.get("current_price_num") or clean_price_float(p.get("current_price")),
                                "last_seen": (now // 86400) * 86400,
                                "last_notified": now,
                            }

            if not dry_run:
                save_state(state, now)
    finally:
        if not dry_run:
            save_state(state, now)

    elapsed = time.monotonic() - run_start
    mode_tag = " [DRY-RUN]" if dry_run else ""
    print(
        f"\n[*] Corrida finalizada en {elapsed:.1f}s{mode_tag} | "
        f"Únicos: {total_found} | Omitidos sin stock: {total_oos} | Notificados: {total_notified}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor de descuentos Falabella Perú")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Escanea y verifica stock sin enviar a Discord ni modificar seen.json",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Ejecuta el monitor en bucle continuo (útil para PC o VPS)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Segundos de espera entre corridas cuando se usa --loop (por defecto: 300)",
    )
    args = parser.parse_args()

    if not args.loop:
        run_once(dry_run=args.dry_run)
        return 0

    print(f"[*] Modo loop activo (intervalo: {args.interval}s). Ctrl+C para detener.")
    try:
        while True:
            try:
                run_once(dry_run=args.dry_run)
            except Exception as e:
                print(f"[!] Error inesperado en la corrida: {e}")
            time.sleep(max(10, args.interval))
    except KeyboardInterrupt:
        print("\n[*] Monitor detenido por el usuario.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
