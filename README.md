# Monitor de descuentos Falabella Perú

Escanea categorías de falabella.com.pe cada hora y notifica por Discord las mejores ofertas con descuento configurado por categoría.

## Umbrales de Descuento por Defecto

- **Moda Hombre**: $\ge$ 60% (tope de precio S/250)
- **Zapatillas Hombre**: $\ge$ 60% (tope de precio S/250)
- **Smartphones**: $\ge$ 40%
- **Línea Blanca**: $\ge$ 40%
- **TV / Televisores**: $\ge$ 40%

---

## Webhooks por Canal en Discord (Opcional)

Puedes enviar todas las alertas a un solo canal o separar cada categoría en su propio canal de Discord.

### Opción A: Webhook Único (Canal general)
Solo configura la variable `DISCORD_WEBHOOK_URL`. Todas las categorías enviarán sus ofertas a este webhook.

### Opción B: Canales Dedicados por Categoría
Configura las siguientes variables de entorno o Secrets en GitHub:
- `DISCORD_WEBHOOK_MODA_HOMBRE`
- `DISCORD_WEBHOOK_ZAPATILLAS`
- `DISCORD_WEBHOOK_SMARTPHONES`
- `DISCORD_WEBHOOK_LINEA_BLANCA`
- `DISCORD_WEBHOOK_TV`

*(Si alguna de estas variables no está configurada, usará automáticamente el webhook global `DISCORD_WEBHOOK_URL`).*

---

## 1. Probar localmente

```bash
pip install -r requirements.txt

# Ejemplo con un solo webhook global:
$env:DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
python monitor.py
```

## 2. Subir a GitHub Actions

1. Subir el repositorio (privado) a GitHub.
2. En GitHub: **Settings** $\rightarrow$ **Secrets and variables** $\rightarrow$ **Actions** $\rightarrow$ **New repository secret**.
3. Crea `DISCORD_WEBHOOK_URL` (o los webhooks específicos por categoría deseados).
4. En la pestaña **Actions**, ejecuta el workflow manualmente con **Run workflow** para verificar.

---

## Personalización de Umbrales de Descuento

Puedes cambiar los umbrales enviando variables de entorno en el workflow o localmente:
- `MIN_DISCOUNT_MODA`: Por defecto `"60"`
- `MIN_DISCOUNT_ZAPATILLAS`: Por defecto `"60"`
- `MIN_DISCOUNT_SMARTPHONES`: Por defecto `"40"`
- `MIN_DISCOUNT_LINEA_BLANCA`: Por defecto `"40"`
- `MIN_DISCOUNT_TV`: Por defecto `"40"`
