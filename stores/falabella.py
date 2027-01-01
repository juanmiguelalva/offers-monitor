"""
Motor de scraping para el ecosistema Falabella Perú (Falabella, Sodimac, Tottus).
"""

import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from requests.adapters import HTTPAdapter

from config import (
    MAX_PAGES_PER_SOURCE,
    MAX_WORKERS,
    SELLER_FACET_FALABELLA_ONLY,
    get_webhook_for_source,
    passes_category_filters,
)
from sizes import filter_matching_sizes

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

_SELLER_MAP = {
    "falabella": "Falabella",
    "sodimac": "Sodimac",
    "tottus": "Tottus",
}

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


def _normalize_seller(raw_seller: str | None) -> str:
    cleaned = (raw_seller or "").strip()
    if not cleaned:
        return "Falabella"
    low = cleaned.lower()
    for key, label in _SELLER_MAP.items():
        if key in low:
            return label
    return cleaned


def fetch_page(
    url: str,
    page: int,
    seller_facet: str = SELLER_FACET_FALABELLA_ONLY,
    extra_facet: str | None = None,
    retries: int = 2,
) -> dict | None:
    facets = seller_facet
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


def _fetch_page_with_jitter(
    url: str,
    page: int,
    seller_facet: str,
    extra_facet: str | None = None,
) -> tuple[int, dict | None]:
    time.sleep(random.uniform(0.25, 0.5))
    return page, fetch_page(url, page, seller_facet=seller_facet, extra_facet=extra_facet)


def parse_discount(label: str) -> int:
    digits = re.sub(r"[^\d]", "", label or "")
    return int(digits) if digits else 0


def extract_products(
    page_props: dict,
    min_discount: int,
    category_name: str,
    webhook_url: str,
    size_category: str | None = None,
) -> list[dict]:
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

        name = item.get("displayName", "(sin nombre)")
        if not passes_category_filters(name, best_price_num, category_name):
            continue

        store = _normalize_seller(item.get("sellerName"))
        products.append({
            "id": f"falabella:{prod_id}",
            "store": store,
            "name": name,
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
            "size_category": size_category,
            "stock_unconfirmed": False,
            "matched_sizes": [],
            "size_fallback": False,
        })
    return products


def scan_source(source: dict) -> list[dict]:
    base_url = source["url"]
    extra_facet = source.get("extra_facet")
    seller_facet = source.get("seller_facet", SELLER_FACET_FALABELLA_ONLY)
    max_pages = source.get("max_pages", MAX_PAGES_PER_SOURCE)
    category_name = source["name"]
    min_discount = source["min_discount"]
    size_category = source.get("size_category")
    webhook_url = get_webhook_for_source(source)

    t0 = time.monotonic()
    print(f"[*] Escaneando: {category_name} (mínimo {min_discount}% desc.)")
    first_page = fetch_page(base_url, 1, seller_facet=seller_facet, extra_facet=extra_facet)
    if first_page is None:
        print(f"    [!] No se pudo obtener la página 1 de {category_name}")
        return []

    pagination = first_page.get("pagination", {})
    count = pagination.get("count", 0)
    per_page = pagination.get("perPage", 48) or 48
    total_pages = min(max_pages, max(1, -(-count // per_page)))
    print(f"    -> {count} productos totales, {total_pages} páginas")

    all_products = extract_products(first_page, min_discount, category_name, webhook_url, size_category)
    failed_pages = 0

    if total_pages > 1:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [
                executor.submit(_fetch_page_with_jitter, base_url, p, seller_facet, extra_facet)
                for p in range(2, total_pages + 1)
            ]
            for fut in as_completed(futures):
                _, page_props = fut.result()
                if page_props is None:
                    failed_pages += 1
                    continue
                found = extract_products(page_props, min_discount, category_name, webhook_url, size_category)
                all_products.extend(found)

    elapsed = time.monotonic() - t0
    extra_msg = f", {failed_pages} páginas con error" if failed_pages else ""
    print(f"    <- {category_name}: {len(all_products)} ofertas >= {min_discount}% en {elapsed:.1f}s{extra_msg}")
    return all_products


def check_pdp_stock_and_sizes(
    url: str,
    size_category: str | None = None,
    product_name: str = "",
) -> dict:
    """
    Verifica stock y tallas disponibles en la PDP.
    Retorna dict con:
      - status: "in_stock" | "out_of_stock" | "unconfirmed"
      - size_match: bool
      - matched_sizes: list[str]
      - size_fallback: bool
    """
    if not url:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    time.sleep(random.uniform(0.25, 0.5))
    try:
        resp = get_session().get(url, timeout=12)
    except requests.RequestException:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    if resp.status_code != 200:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    m = NEXT_DATA_RE.search(resp.text)
    if not m:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    try:
        pdp_data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    pd = pdp_data.get("props", {}).get("pageProps", {}).get("productData", {})
    if not isinstance(pd, dict) or not pd:
        return {"status": "unconfirmed", "size_match": True, "matched_sizes": [], "size_fallback": False}

    if pd.get("isOutOfStock") is True:
        return {"status": "out_of_stock", "size_match": False, "matched_sizes": [], "size_fallback": False}

    variants = pd.get("variants", [])
    if not variants:
        matches, display, fallback = filter_matching_sizes([], size_category, product_name)
        return {"status": "in_stock", "size_match": matches, "matched_sizes": display, "size_fallback": fallback}

    active_vars = [
        v for v in variants
        if v.get("isOnlineSellableVisible") or v.get("isHDVisible") or v.get("isCCVisible")
    ]
    if not active_vars:
        return {"status": "out_of_stock", "size_match": False, "matched_sizes": [], "size_fallback": False}

    active_sizes = []
    for v in active_vars:
        attrs = v.get("attributes") or {}
        raw_sz = attrs.get("size") or v.get("size")
        if raw_sz:
            active_sizes.append(str(raw_sz))

    matches, display, fallback = filter_matching_sizes(active_sizes, size_category, product_name)
    return {
        "status": "in_stock",
        "size_match": matches,
        "matched_sizes": display,
        "size_fallback": fallback,
    }
