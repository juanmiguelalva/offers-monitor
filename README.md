# Monitor de descuentos Falabella Perú

Escanea colecciones de ofertas de falabella.com.pe cada hora y notifica
por Discord los productos con descuento >= 60%.

## 1. Probar localmente primero (importante)

Antes de subir esto a GitHub Actions, corre el script en tu propia PC para
confirmar que Falabella no lo bloquea (Cloudflare puede comportarse distinto
desde una IP de datacenter que desde tu conexión residencial).

```bash
pip install -r requirements.txt
python monitor.py
```

Si no configuras `DISCORD_WEBHOOK_URL`, el script solo imprime en consola lo
que hubiera mandado — útil para probar sin spamear el canal.

Si ves errores 403 o el mensaje "no se encontró __NEXT_DATA__" en todas las
páginas, probablemente te está bloqueando el anti-bot. Avísame y ajustamos
la estrategia (rotar user-agent, agregar más delay, etc.).

## 2. Crear el webhook de Discord

1. En tu servidor de Discord, ve al canal donde quieres las alertas.
2. Configuración del canal → Integraciones → Webhooks → Nuevo webhook.
3. Copia la URL del webhook.

## 3. Probar con Discord real

```bash
export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
python monitor.py
```

Deberías ver las alertas llegar al canal. Corre el script una segunda vez
seguida — no debería mandar nada nuevo (por el archivo `seen.json` que
guarda lo ya notificado).

## 4. Subir a GitHub Actions (para que corra solo, cada hora)

1. Crea un repo nuevo (puede ser privado) y sube estos archivos.
2. En el repo: Settings → Secrets and variables → Actions → New repository secret.
   - Name: `DISCORD_WEBHOOK_URL`
   - Value: la URL del webhook.
3. Con eso el workflow en `.github/workflows/monitor.yml` ya queda activo,
   corriendo cada hora en punto. También puedes dispararlo manualmente
   desde la pestaña "Actions" del repo (botón "Run workflow").

## Ajustar el alcance

- `MIN_DISCOUNT` (por defecto 60): cambialo en `monitor.py` o en el workflow.
- `SOURCES`: lista de URLs a escanear. Empezamos con colecciones curadas
  de ofertas (chicas, rápidas). Para ampliar cobertura más adelante,
  se agregan URLs de categorías completas (ej. Moda Hombre, Tecnología) —
  ojo que esas son mucho más grandes (miles de páginas), así que conviene
  ir de a poco y vigilar que no te bloqueen.
- `MAX_PAGES_PER_SOURCE`: límite de seguridad para no escanear una fuente
  gigante por accidente.

## Notas

- El script no usa sesión ni cookies personales — el catálogo público de
  Falabella no las requiere para ver precios/descuentos.
- Falabella usa Cloudflare. Si empieza a bloquear las requests (403 seguido),
  las opciones son: bajar la frecuencia, agregar más delay entre requests,
  o como último recurso pasar a un headless browser (Playwright) que
  resuelve el challenge de JS — más pesado pero más resistente.
