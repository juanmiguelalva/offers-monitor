# Monitor de descuentos multitienda (Perú)

Escanea ofertas de tiendas oficiales del ecosistema Falabella (**Falabella, Sodimac y Tottus**), filtra por tus **tallas en stock**, y notifica en streaming a Discord apenas termina cada categoría.

## Estructura modular

- `config.py` — categorías, umbrales, colores por tienda y variables de entorno.
- `sizes.py` — normalizador y filtro inteligente de tallas (`S/M/L`, `30–34`, `40/30/30`, `44/34/34`, zapatillas `EU 40–42.5` / `US 7.5–9`).
- `stores/falabella.py` — motor de scraping concurrente para Falabella, Sodimac y Tottus.
- `monitor.py` — orquestador, estado `seen.json` prefijado por tienda, caché de agotados y envío a Discord.

## Características

- **Filtro inteligente de tallas (sin requests extra):**
  - **Ropa superior:** `S`, `M`, `L` (`Small`, `Medium`, `Large`, `S/M`, `M/L`, `CH`, `MED`, `GDE`).
  - **Pantalones / jeans / joggers:** `30–34` (reconoce `40/30/30`, `42/32/32`, `44/34/34`, `30x32`, `W30`, `W32`, `W34`, escala EU `40`/`42`/`44`).
  - **Zapatillas:** EU `40–42.5` / US `7.5–9` / `25.5–27 cm`.
  - Si un producto es `Talla Única` o no trae tallas legibles, igual se envía avisando.
  - Cada alerta de ropa o calzado muestra **`📏 Tallas en stock: ...`**.
- **Multitienda oficial:** etiqueta cada alerta con `[Falabella]`, `[Sodimac]` o `[Tottus]` y su color propio.
- **Precios CMR vs. Internet:** detecta y etiqueta precios exclusivos **`💳 Precio CMR`**.
- **Stock PDP en 3 estados:** `in_stock`, `out_of_stock` (cacheados 2h en `.cache/oos_cache.json`) y `unconfirmed` (`⚠️ Stock sin confirmar`).
- **Memoria inteligente (`seen.json`):** expira productos tras **7 días**, re-notifica si bajan **≥ 5%**, y limita commits automáticos a **4–8 por día** preservando el estado en caché de Actions.

## Categorías y umbrales por defecto

| Categoría | Tiendas | Descuento mín. | Webhook opcional |
|---|---|---|---|
| **Moda Hombre** (≤ S/ 250) | Falabella | `>= 60%` | `DISCORD_WEBHOOK_MODA_HOMBRE` |
| **Zapatillas Hombre** (≤ S/ 250) | Falabella | `>= 60%` | `DISCORD_WEBHOOK_ZAPATILLAS` |
| **Smartphones** | Falabella, Sodimac, Tottus | `>= 40%` | `DISCORD_WEBHOOK_SMARTPHONES` |
| **Línea Blanca** | Falabella, Sodimac, Tottus | `>= 40%` | `DISCORD_WEBHOOK_LINEA_BLANCA` |
| **TV / Televisores** | Falabella, Sodimac, Tottus | `>= 40%` | `DISCORD_WEBHOOK_TV` |
| **Laptops / Cómputo** | Falabella, Sodimac, Tottus | `>= 40%` | `DISCORD_WEBHOOK_LAPTOPS` |
| **Hogar / Muebles / Sillas** | Falabella, Sodimac, Tottus | `>= 50%` | `DISCORD_WEBHOOK_HOGAR` |
| **FLASH (cualquier categoría)** | Todas | `>= 70%` | `DISCORD_WEBHOOK_FLASH` (`@here`) |

*(Cualquier webhook opcional no configurado usa automáticamente `DISCORD_WEBHOOK_URL`).*

---

## 1. Crear los canales de Discord para Laptops y Hogar

1. En tu servidor de Discord, crea los canales `#laptops` y `#hogar-muebles`.
2. En cada canal: **Editar canal (⚙️) → Integraciones → Webhooks → Nuevo Webhook → Copiar URL del webhook**.
3. En GitHub: **Settings → Secrets and variables → Actions → New repository secret**:
   - `DISCORD_WEBHOOK_LAPTOPS` → URL de `#laptops`
   - `DISCORD_WEBHOOK_HOGAR` → URL de `#hogar-muebles`

---

## 2. Pasar el repo a público (minutos ilimitados en GitHub Actions)

El historial de Git no contiene `.env`, webhooks reales ni tokens. Todos los webhooks están seguros en GitHub Secrets.

1. En GitHub (`juanmiguelalva/offers-monitor`), ve a **Settings**.
2. Baja hasta **Danger Zone → Change repository visibility**.
3. Selecciona **Change visibility → Change to public** y confirma.
4. No necesitas reconfigurar Secrets ni `cron-job.org`.

---

## 3. Probar localmente

```bash
pip install -r requirements.txt

# Probar sin enviar a Discord ni modificar seen.json
python monitor.py --dry-run

# Ejecutar una vez enviando a Discord (lee .env automáticamente)
python monitor.py

# Ejecutar en bucle continuo (ej. cada 5 minutos)
python monitor.py --loop --interval 300
```

---

## 4. Configuración en GitHub Actions + cron-job.org

El workflow usa únicamente `workflow_dispatch`, disparado puntualmente por `cron-job.org`:

- **URL:** `https://api.github.com/repos/juanmiguelalva/offers-monitor/actions/workflows/monitor.yml/dispatches`
- **Method:** `POST` · **Timezone:** `America/Lima`
- **Headers:** `Authorization: Bearer <TOKEN>`, `Accept: application/vnd.github+json`, `Content-Type: application/json`
- **Body:** `{"ref":"main"}`
- **Job 1 (`Falabella Madrugada`):** `0,30 0-7,23 * * *` (cada 30 min)
- **Job 2 (`Falabella Dia`):** `0 8-22 * * *` (cada 1 hora)
