# Pulso RD — puesta en marcha (3 pasos)

1. GitHub: crear repositorio PÚBLICO, subir esta carpeta completa.
2. Settings > Secrets > Actions: ANTHROPIC_API_KEY (obligatorio). Opcional: TELEGRAM_TOKEN y TELEGRAM_CHAT.
3. Settings > Pages > Source: "Deploy from a branch", rama main, carpeta /docs. Luego Actions > "Actualizar noticias" > Run workflow.

Desde ahí corre cada 2 horas sin intervención. El sitio queda en https://USUARIO.github.io/REPO/ y se instala como app desde el navegador (PWA).
Dominio propio: Settings > Pages > Custom domain.

Cambiar nombre, lema o fuentes: config.json. Un feed caído se omite solo.
Modelo: variable CLAUDE_MODEL (por defecto claude-haiku-5-5).
Regla del sistema: solo titular y resumen propios + enlace a la fuente original; no copia texto ni imágenes.

## Complementos
- Pistas ciudadanas: crear un Google Form que llegue a tu correo y pegar su enlace en config.json ("tips_url"). Nada se publica sin que tú lo leas.
- Tope de gasto: fijar límite mensual en la consola de Anthropic (Settings > Limits).
- Latido: data/heartbeat.txt cambia cada semana para que GitHub no desactive el cron por inactividad. Revisar la pestaña Actions una vez al mes.
- Filtro de temas sensibles (menores, abuso sexual, suicidio): lista fija en build.py (BLOCK), independiente del modelo. Nombres de acusados: prohibidos en el prompt.

## v3
- Errores de API: ya no descartan noticias; el workflow sale en ROJO si todas las llamadas fallan. Sin clave: no publica nada.
- Filtro fijo: sexual/suicidio, personas detenidas/acusadas/imputadas (no se publican) y menores solo junto a hechos de daño.
- Visual: tarjetas con portada por categoría, destacada arriba, modo oscuro, botón Compartir por WhatsApp. Hasta 30 noticias en una sola página.
- docs/resumen.png: tarjeta vertical diaria con 5 titulares (estado de WhatsApp, TikTok, Instagram). Con site_url en config.json se usa como vista previa al compartir el enlace.
- Rellenar en config.json: "contacto" (correo de rectificaciones, aparece en el pie) y, cuando exista, "site_url".
- Costo: solo la API de Claude (fijar tope mensual). Hosting y sitio: gratis.

## v4
- OBLIGATORIO antes de publicar: "contacto" en config.json. Sin él, el sistema se niega a publicar (workflow en rojo).
- "edicion" en config.json: texto del pie. Por defecto neutral ("Pulso RD").
- Primera prueba: Actions > Actualizar noticias > Run workflow. Si sale en rojo con error de API, revisar clave, modelo (CLAUDE_MODEL) o tope de gasto.
- La tarjeta resumen.png se genera una vez al día después de las 7 a. m. (hora RD).
- Fuentes: uso no comercial. Si algún día se monetiza, revisar los términos de cada feed.
