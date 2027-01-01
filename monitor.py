"""
Monitor de descuentos multitienda (Perú)
----------------------------------------
Orquesta el escaneo paralelo en 6 tiendas oficiales:
  - Ecosistema Falabella: Falabella, Sodimac, Tottus (stores/falabella.py)
  - Ecosistema VTEX: Oechsle, PlazaVea, Promart (stores/vtex.py)

Aplica filtro inteligente de tallas en stock y notifica en streaming a Discord.
"""

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from config import (
    CACHE_DIR,
    FLASH_MENTION,
    FLASH_MIN_DISCOUNT,
    GLOBAL_DISCORD_WEBHOOK_FLASH,
    MAX_WORKERS,
    OOS_CACHE_FILE,
    OOS_CACHE_TTL_SECONDS,
    PRICE_DROP_RATIO,
    SEEN_FILE,
    SEEN_TTL_SECONDS,
    SOURCES,
    STORE_COLORS,
    get_webhook_for_source,
)
from stores.falabella import (
    check_pdp_stock_and_sizes,
    clean_price_float,
    scan_source as scan_falabella_source,
)
from stores.vtex import scan_source as scan_vtex_source

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# ESTADO
# ---------------------------------------------------------------------------

def _prefix_legacy_id(raw_id: str) -> str:
    s = str(raw_id)
    return s if ":" in s else f"falabella:{s}"


def load_state(now: int | None = None) -> dict:
    """
    Carga seen.json en el formato:
      {"products": {"<tienda>:<id>": {"price": float, "last_seen": int, "last_notified": int}}}
    y oos_cache desde .cache/oos_cache.json. Migra automáticamente IDs legacy sin prefijo.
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
                state["products"][_prefix_legacy_id(item_id)] = {
                    "price": 0.0,
                    "last_seen": day_ts,
                    "last_notified": now,
                }
        elif isinstance(data, dict):
            if "products" in data and isinstance(data["products"], dict):
                for k, v in data["products"].items():
                    pid = _prefix_legacy_id(k)
                    if isinstance(v, dict):
                        state["products"][pid] = {
                            "price": clean_price_float(v.get("price")),
                            "last_seen": int(v.get("last_seen", day_ts)),
                            "last_notified": int(v.get("last_notified", now)),
                        }
                    else:
                        state["products"][pid] = {
                            "price": clean_price_float(v),
                            "last_seen": day_ts,
                            "last_notified": now,
                        }
                oos_raw = data.get("oos_cache", {})
                if isinstance(oos_raw, dict):
                    for k, ts in oos_raw.items():
                        try:
                            state["oos_cache"][_prefix_legacy_id(k)] = int(ts)
                        except (ValueError, TypeError):
                            pass
            else:
                for k, v in data.items():
                    state["products"][_prefix_legacy_id(k)] = {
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
                        pid = _prefix_legacy_id(k)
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
# DISCORD
# ---------------------------------------------------------------------------

def _build_embed(p: dict, is_flash: bool = False) -> dict:
    store = p.get("store", "Falabella")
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
        title_prefix = f"⚡ [FLASH] [{store}] "
        embed_color = 0xFFD700
        footer_text = f"{store} · {p['category']} · Oferta Flash >= {FLASH_MIN_DISCOUNT}%"
    else:
        title_prefix = f"[{store}] "
        embed_color = STORE_COLORS.get(store, 0xEB0029)
        footer_text = f"{store} · {p['category']}"

    description = f"**-{p['discount']}%**  ·  {price_line}\n{p['brand']}  ·  *{footer_text}*"

    matched_sizes = p.get("matched_sizes") or []
    if matched_sizes:
        sizes_text = ", ".join(matched_sizes)
        if p.get("size_fallback"):
            description += f"\n📏 *Tallas: {sizes_text}*"
        else:
            description += f"\n📏 **Tallas en stock:** {sizes_text}"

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
            store_tag = f"[{p.get('store', 'Falabella')}]"
            cmr_tag = " [CMR]" if p.get("is_cmr_only") else ""
            stock_tag = " [Stock sin confirmar]" if p.get("stock_unconfirmed") else ""
            drop_tag = f" [Bajó de S/ {p['old_price']}]" if p.get("is_price_drop") else ""
            sizes = p.get("matched_sizes") or []
            sizes_tag = f" [Tallas: {', '.join(sizes)}]" if sizes else ""
            print(
                f"      - {store_tag} -{p['discount']}% S/ {p['current_price']}"
                f"{cmr_tag}{drop_tag}{sizes_tag}{stock_tag} | {p['name']} | {p['url']}"
            )
        return list(products)

    if not webhook_url:
        print(f"[!] Webhook no configurado para {products[0]['category']} — mostrando en consola:")
        for p in products:
            print(f"    - [{p.get('store', 'Falabella')}] [{p['category']}] {p['name']} (-{p['discount']}%) {p['url']}")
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

def _scan_dispatch(source: dict) -> list[dict]:
    engine = source.get("store_engine", "falabella")
    if engine == "falabella":
        return scan_falabella_source(source)
    if engine == "vtex":
        return scan_vtex_source(source)
    print(f"[!] Motor desconocido '{engine}' para {source.get('name')}")
    return []


def _process_source(
    source: dict,
    state: dict,
    seen_this_run: set[str],
    state_lock: threading.Lock,
    now: int,
    day_ts: int,
    dry_run: bool,
) -> tuple[int, int, int, int]:
    found = _scan_dispatch(source)
    unique_cat = []
    with state_lock:
        for p in found:
            pid = str(p["id"])
            if pid in seen_this_run:
                continue
            seen_this_run.add(pid)
            unique_cat.append(p)
        candidates = [p for p in unique_cat if should_notify(p, state, now)]
        if not candidates:
            if not dry_run:
                save_state(state, now)
            return len(unique_cat), 0, 0, 0

        already_verified = [p for p in candidates if p.get("pdp_verified")]
        need_pdp = []
        oos_count = 0
        oos_cache = state["oos_cache"]
        for p in candidates:
            if p.get("pdp_verified"):
                continue
            pid = str(p["id"])
            oos_ts = oos_cache.get(pid)
            if oos_ts and (now - oos_ts < OOS_CACHE_TTL_SECONDS):
                oos_count += 1
                continue
            need_pdp.append(p)

    notify_products = list(already_verified)
    no_size_count = 0

    if need_pdp:
        print(f"    [*] Verificando stock/tallas PDP para {len(need_pdp)} candidatos de {source['name']}...")
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            future_map = {
                executor.submit(
                    check_pdp_stock_and_sizes,
                    p["url"],
                    p.get("size_category"),
                    p.get("name", ""),
                ): p
                for p in need_pdp
            }
            for fut in as_completed(future_map):
                p = future_map[fut]
                res = fut.result()
                status = res["status"]
                if status == "out_of_stock":
                    with state_lock:
                        state["oos_cache"][str(p["id"])] = now
                    oos_count += 1
                    print(f"      [X] Sin stock confirmado: {p['name']} (S/ {p['current_price']})")
                elif status == "unconfirmed":
                    p["stock_unconfirmed"] = True
                    notify_products.append(p)
                elif not res["size_match"]:
                    no_size_count += 1
                    print(f"      [X] Sin tu talla en stock: {p['name']} (S/ {p['current_price']})")
                else:
                    p["matched_sizes"] = res.get("matched_sizes", [])
                    p["size_fallback"] = res.get("size_fallback", False)
                    notify_products.append(p)

    notified_count = 0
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

        with state_lock:
            for p in notify_products:
                pid = str(p["id"])
                if pid in delivered_ids:
                    notified_count += 1
                    if not dry_run:
                        state["products"][pid] = {
                            "price": p.get("current_price_num") or clean_price_float(p.get("current_price")),
                            "last_seen": day_ts,
                            "last_notified": now,
                        }

    if not dry_run:
        with state_lock:
            save_state(state, now)

    return len(unique_cat), oos_count, no_size_count, notified_count


def _run_store_group(
    group_sources: list[dict],
    state: dict,
    seen_this_run: set[str],
    state_lock: threading.Lock,
    now: int,
    day_ts: int,
    dry_run: bool,
) -> tuple[int, int, int, int]:
    found = oos = no_size = notified = 0
    for source in group_sources:
        try:
            f, o, ns, n = _process_source(source, state, seen_this_run, state_lock, now, day_ts, dry_run)
            found += f
            oos += o
            no_size += ns
            notified += n
        except Exception as e:
            print(f"[!] Error escaneando {source.get('store_name', 'Falabella')} / {source.get('name')}: {e}")
    return found, oos, no_size, notified


def run_once(dry_run: bool = False) -> None:
    run_start = time.monotonic()
    now = int(time.time())
    day_ts = (now // 86400) * 86400
    state = load_state(now)
    seen_this_run: set[str] = set()
    state_lock = threading.Lock()

    groups: dict[str, list[dict]] = {}
    for source in SOURCES:
        grp = source.get("store_group") or source.get("store_engine", "falabella")
        groups.setdefault(grp, []).append(source)

    total_found = total_oos = total_no_size = total_notified = 0
    try:
        with ThreadPoolExecutor(max_workers=max(1, len(groups))) as executor:
            futures = [
                executor.submit(
                    _run_store_group,
                    grp_sources,
                    state,
                    seen_this_run,
                    state_lock,
                    now,
                    day_ts,
                    dry_run,
                )
                for grp_sources in groups.values()
            ]
            for fut in as_completed(futures):
                f, o, ns, n = fut.result()
                total_found += f
                total_oos += o
                total_no_size += ns
                total_notified += n
    finally:
        if not dry_run:
            save_state(state, now)

    elapsed = time.monotonic() - run_start
    mode_tag = " [DRY-RUN]" if dry_run else ""
    print(
        f"\n[*] Corrida finalizada en {elapsed:.1f}s{mode_tag} | "
        f"Únicos: {total_found} | Sin stock: {total_oos} | Sin tu talla: {total_no_size} | Notificados: {total_notified}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor de descuentos multitienda (Perú)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Escanea y verifica stock/tallas sin enviar a Discord ni modificar seen.json",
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
