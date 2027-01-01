# Monitor de descuentos Falabella Perú

Escanea categorías de `falabella.com.pe` (solo **Vendido por Falabella**) y notifica en streaming a Discord las mejores ofertas apenas termina cada categoría.

## Características

- **Escaneo concurrente:** usa `requests.Session` por hilo y `ThreadPoolExecutor` con reintentos y backoff exponencial.
- **Notificación en streaming:** envía alertas a Discord apenas termina cada categoría (sin esperar a que terminen las 5).
- **Precios CMR vs. Internet:** detecta precios exclusivos de Tarjeta CMR y los etiqueta con `💳 Precio CMR`, mostrando también el precio internet si existe, además de calcular el descuento real respecto al precio tachado.
- **Verificación de stock en 3 estados:** consulta el PDP de forma concurrente (`in_stock`, `out_of_stock`, `unconfirmed`). Los sin stock confirmados se cachean por **2 horas**; si la consulta falla (`403`/timeout), la oferta igual se envía marcada como `⚠️ Stock sin confirmar`.
- **Memoria inteligente (`seen.json`):** expira productos tras **7 días** sin aparecer y re-notifica si bajan **≥ 5%** respecto al último precio avisado.
- **Ofertas FLASH (`≥ 70%`):** envía mención configurable (`FLASH_MENTION`, por defecto `@here`) en el canal Flash.

## Umbrales de descuento por defecto

- **Moda Hombre:** `>= 60%` (tope de precio S/ 250)
- **Zapatillas Hombre:** `>= 60%` (tope de precio S/ 250)
- **Smartphones:** `>= 40%`
- **Línea Blanca:** `>= 40%`
- **TV / Televisores:** `>= 40%`
- **FLASH:** `>= 70%`

---

## Webhooks por canal en Discord (opcional)

- **Opción A (único canal):** configura solo `DISCORD_WEBHOOK_URL`.
- **Opción B (por categoría):** configura `DISCORD_WEBHOOK_MODA_HOMBRE`, `DISCORD_WEBHOOK_ZAPATILLAS`, `DISCORD_WEBHOOK_SMARTPHONES`, `DISCORD_WEBHOOK_LINEA_BLANCA`, `DISCORD_WEBHOOK_TV` (las que no estén definidas usan `DISCORD_WEBHOOK_URL`).
- **Canal Flash:** `DISCORD_WEBHOOK_FLASH` y `FLASH_MENTION` (`@here` por defecto; déjalo vacío si no quieres mención).

---

## 1. Probar localmente

```bash
pip install -r requirements.txt

# Probar sin enviar a Discord ni modificar seen.json
python monitor.py --dry-run

# Ejecutar una vez enviando a Discord (lee .env automáticamente)
python monitor.py

# Ejecutar en bucle continuo (ej. cada 5 minutos en tu PC o VPS)
python monitor.py --loop --interval 300
```

---

## 2. Configurar en GitHub Actions + cron-job.org (recomendado)

El `schedule` nativo de GitHub Actions suele retrasarse o saltarse corridas en horas pico. Para ejecuciones puntuales (especialmente en madrugada) y cuidar el límite de 2,000 min/mes de un repo privado, el workflow usa únicamente `workflow_dispatch`, disparado por `cron-job.org`.

### Paso A: Crear un Fine-Grained PAT en GitHub

1. Ve a **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. **Repository access:** elige **Only select repositories** → `offers-monitor`.
3. **Permissions → Repository permissions → Actions:** `Read and write`.
4. Genera el token y cópialo.

> **¿No quieres renovarlo manualmente?** Los tokens *fine-grained* expiran como máximo en 1 año. Si prefieres no renovarlo nunca, puedes usar un **Personal access token (classic)** con **Expiration: No expiration** y los scopes `repo` y `workflow` (es más amplio en permisos, así que úsalo solo si aceptas ese compromiso).

### Paso B: Crear 2 jobs en [cron-job.org](https://cron-job.org) (gratis)

Para ambos jobs usa:
- **URL:** `https://api.github.com/repos/juanmiguelalva/offers-monitor/actions/workflows/monitor.yml/dispatches`
- **Request method:** `POST`
- **Timezone:** `America/Lima` (GMT-5)
- **Headers:**
  - `Authorization`: `Bearer <TU_FINE_GRAINED_PAT>`
  - `Accept`: `application/vnd.github+json`
  - `Content-Type`: `application/json`
- **Request body:**
  ```json
  {"ref":"main"}
  ```

Configura los horarios así:
1. **Job 1 — Madrugada (cada 30 min de 23:30 a 07:00 PE):**
   - Selecciona en *Custom schedule*:
     - **Minutos:** `0` y `30`
     - **Horas:** `0, 1, 2, 3, 4, 5, 6, 7, 23`
   - *(Si quieres excluir las 07:30 y 23:00 exactas, puedes usar dos jobs: uno de horas `0–6` con minutos `0,30`, y otro con `7:00` y `23:30`).*
2. **Job 2 — Día (cada 1 hora de 08:00 a 22:00 PE):**
   - **Minutos:** `0`
   - **Horas:** `8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22`

> **Consumo estimado:** 33 ejecuciones/día (~1 min facturado c/u en Actions) ≈ **990 min/mes**, muy por debajo del límite gratuito de 2,000 min/mes para repositorios privados.

---

## Personalización de umbrales y menciones

Puedes ajustar las variables en el workflow o en tu `.env`:
- `MIN_DISCOUNT_MODA` (defecto `60`)
- `MIN_DISCOUNT_ZAPATILLAS` (defecto `60`)
- `MIN_DISCOUNT_SMARTPHONES` (defecto `40`)
- `MIN_DISCOUNT_LINEA_BLANCA` (defecto `40`)
- `MIN_DISCOUNT_TV` (defecto `40`)
- `MIN_DISCOUNT_FLASH` (defecto `70`)
- `FLASH_MENTION` (defecto `@here`)
