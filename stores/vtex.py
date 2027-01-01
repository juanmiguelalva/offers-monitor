"""
Motor de scraping genérico para tiendas VTEX en Perú (Oechsle, PlazaVea, Promart).
Consulta directamente la Search API JSON de VTEX filtrando únicamente por
vendedor oficial (sellerId=1), ordenado por mayor descuento (OrderByBestDiscountDESC),
y verifica stock y tallas dentro del mismo JSON sin hacer requests PDP extra.
"""

import random
import threading
import time

import requests
from requests.adapters import HTTPAdapter

from config import get_webhook_for_source, passes_category_filters
from sizes import filter_matching_sizes

PAGE_SIZE = 50
DEFAULT_MAX_PAGES = 10  # 500 productos con mayor descuento por categoría

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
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


def _fmt_price(val: float) -> str:
    txt = f"{val:,.2f}"
    if txt.endswith(".00"):
        return txt[:-3]
    return txt.rstrip("0").rstrip(".")


def _fetch_vtex_page(
    base_url: str,
    category_path: str,
    page: int,
    max_price: int | float | None = None,
    retries: int = 2,
) -> list[dict] | None:
    start = page * PAGE_SIZE
    end = start + PAGE_SIZE - 1
    params = [
        f"fq=C:{category_path}",
        "fq=sellerId:1",
    ]
    if max_price is not None:
        params.append(f"fq=P:[0%20TO%20{max_price}]")
    params.append("O=OrderByBestDiscountDESC")
    params.append(f"_from={start}")
    params.append(f"_to={end}")
    url = f"{base_url.rstrip('/')}/api/catalog_system/pub/products/search?{'&'.join(params)}"

    session = get_session()
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=20)
        except requests.RequestException as e:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            print(f"  [!] Error de red VTEX en {url}: {e}")
            return None

        if resp.status_code == 403:
            print(f"  [!] 403 Forbidden VTEX en {url}")
            return None

        if resp.status_code == 429 or resp.status_code >= 500:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            print(f"  [!] HTTP {resp.status_code} VTEX en {url}")
            return None

        if resp.status_code not in (200, 206):
            print(f"  [!] HTTP {resp.status_code} VTEX en {url}")
            return None

        try:
            data = resp.json()
            return data if isinstance(data, list) else []
        except ValueError as e:
            print(f"  [!] JSON inválido VTEX en {url}: {e}")
            return None

    return None


def _extract_sku_size(item: dict, product_name: str) -> str | None:
    for key in ("Talla", "Tallas", "Tamaño", "Size"):
        val = item.get(key)
        if isinstance(val, list) and val:
            s = str(val[0]).strip()
            if s:
                return s
        elif isinstance(val, str) and val.strip():
            return val.strip()

    item_name = (item.get("name") or "").strip()
    if item_name and item_name.lower() != (product_name or "").strip().lower():
        return item_name
    return None


def extract_products(
    items_json: list[dict],
    source: dict,
    webhook_url: str,
) -> tuple[list[dict], int, int]:
    """
    Extrae ofertas válidas del vendedor oficial (sellerId == '1') con stock.
    Retorna: (productos_validos, page_max_discount, skipped_no_size)
    """
    store_name = source["store_name"]
    store_slug = source["store_slug"]
    category_name = source["name"]
    min_discount = source["min_discount"]
    max_price = source.get("max_price")
    size_category = source.get("size_category")

    products = []
    page_max_discount = 0
    skipped_no_size = 0

    for prod in items_json:
        prod_id = prod.get("productId")
        if not prod_id:
            continue

        product_name = (prod.get("productName") or "(sin nombre)").strip()
        skus = prod.get("items") or []

        best_price = 0.0
        best_list_price = 0.0
        active_sizes = []
        image_url = None

        for sku in skus:
            official_offer = None
            for sel in sku.get("sellers") or []:
                if str(sel.get("sellerId")) == "1":
                    co = sel.get("commertialOffer") or {}
                    qty = co.get("AvailableQuantity") or 0
                    price = float(co.get("Price") or 0.0)
                    if qty > 0 and price > 0:
                        official_offer = co
                        break

            if not official_offer:
                continue

            price = float(official_offer.get("Price") or 0.0)
            list_price = float(official_offer.get("ListPrice") or 0.0)
            if best_price == 0.0 or price < best_price:
                best_price = price
                best_list_price = list_price

            if image_url is None:
                imgs = sku.get("images") or []
                if imgs:
                    image_url = imgs[0].get("imageUrl")

            if size_category:
                sz = _extract_sku_size(sku, product_name)
                if sz:
                    active_sizes.append(sz)

        if best_price <= 0:
            continue

        if max_price is not None and best_price > float(max_price):
            continue

        discount = 0
        if best_list_price > best_price > 0:
            discount = round((1 - best_price / best_list_price) * 100)

        if discount > page_max_discount:
            page_max_discount = discount

        if discount < min_discount:
            continue

        if not passes_category_filters(product_name, best_price, category_name):
            continue

        matched_sizes: list[str] = []
        size_fallback = False
        if size_category:
            matches, matched_sizes, size_fallback = filter_matching_sizes(
                active_sizes,
                size_category,
                product_name,
            )
            if not matches:
                skipped_no_size += 1
                continue

        if image_url is None and skus:
            imgs = skus[0].get("images") or []
            if imgs:
                image_url = imgs[0].get("imageUrl")

        products.append({
            "id": f"{store_slug}:{prod_id}",
            "store": store_name,
            "name": product_name,
            "brand": prod.get("brand", ""),
            "discount": discount,
            "current_price": _fmt_price(best_price),
            "current_price_num": best_price,
            "cmr_price": None,
            "internet_price": _fmt_price(best_price),
            "original_price": _fmt_price(best_list_price) if best_list_price > best_price else None,
            "is_cmr_only": False,
            "url": prod.get("link", ""),
            "image": image_url,
            "category": category_name,
            "webhook_url": webhook_url,
            "size_category": size_category,
            "stock_unconfirmed": False,
            "pdp_verified": True,
            "matched_sizes": matched_sizes,
            "size_fallback": size_fallback,
        })

    return products, page_max_discount, skipped_no_size


def scan_source(source: dict) -> list[dict]:
    base_url = source["base_url"]
    store_name = source["store_name"]
    category_path = source["vtex_category"]
    category_name = source["name"]
    min_discount = source["min_discount"]
    max_price = source.get("max_price")
    max_pages = source.get("max_pages", DEFAULT_MAX_PAGES)
    webhook_url = get_webhook_for_source(source)

    t0 = time.monotonic()
    print(f"[*] Escaneando [{store_name}]: {category_name} (mínimo {min_discount}% desc.)")
    all_products = []
    total_skipped_size = 0

    for page in range(max_pages):
        if page > 0:
            time.sleep(random.uniform(0.2, 0.4))
        data = _fetch_vtex_page(base_url, category_path, page, max_price=max_price)
        if data is None or not data:
            break

        found, page_max_disc, skipped_size = extract_products(data, source, webhook_url)
        all_products.extend(found)
        total_skipped_size += skipped_size

        # Corte temprano: VTEX ordena por OrderByBestDiscountDESC
        if len(data) < PAGE_SIZE or page_max_disc < min_discount:
            break

    elapsed = time.monotonic() - t0
    size_note = f" ({total_skipped_size} sin tu talla)" if total_skipped_size else ""
    print(f"    <- [{store_name}] {category_name}: {len(all_products)} ofertas >= {min_discount}%{size_note} en {elapsed:.1f}s")
    return all_products
