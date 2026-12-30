#!/usr/bin/env python3
"""Pulso RD: agregador automático.
Una noticia = un resumen propio (síntesis de 1-3 fuentes) + botones a cada fuente original.
No copia texto ni imágenes. Filtros deterministas además del prompt."""
import os, json, hashlib, html, time, re, sys, unicodedata, datetime as dt
import feedparser, requests

ROOT = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.getenv("CONFIG", os.path.join(ROOT, "config.json")), encoding="utf-8"))
DATA = os.path.join(ROOT, "data", "news.json")
SKIP = os.path.join(ROOT, "data", "skipped.json")
OUT = os.path.join(ROOT, "docs")
API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
DR = dt.timezone(dt.timedelta(hours=-4))  # hora de República Dominicana (sin horario de verano)
UA = "Mozilla/5.0 (compatible; PulsoRD/1.0; +noticias automaticas)"
DRY = os.getenv("DRY") == "1"  # solo para pruebas locales sin clave
MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")
FALLBACK = "claude-sonnet-5-5"
TG_TOKEN, TG_CHAT = os.getenv("TELEGRAM_TOKEN", ""), os.getenv("TELEGRAM_CHAT", "")
CATS = ["Nacional", "Economía", "Mundo", "Deportes", "Tecnología", "Salud"]
ICON = {"Nacional": "🇩🇴", "Economía": "📈", "Mundo": "🌎", "Deportes": "⚽", "Tecnología": "💻", "Salud": "🩺"}
GRAD = {"Nacional": "#0b3d91,#1c6dd0", "Economía": "#0f766e,#14b8a6", "Mundo": "#6d28d9,#a855f7",
        "Deportes": "#c2410c,#fb923c", "Tecnología": "#0e7490,#22d3ee", "Salud": "#be123c,#fb7185"}

# 1) Siempre bloqueado: sexual, suicidio.
HARD = re.compile(r"\b(violaci[oó]n|violad[oa]|abuso sexual|agresi[oó]n sexual|acoso sexual|incesto|pederast\w*|"
                  r"pornograf\w*|suicid\w*|se quit[oó] la vida|ahorcad[oa]|feminicidio|estupro)\b", re.I)
HARD_EN = re.compile(r"\b(rape[sd]?|raping|sexual(ly)? (assault|abuse)\w*|child (abuse|porn)\w*|molest\w*|suicide|killed (him|her)self|took (his|her) own life)\b", re.I)
ACUSA_EN = re.compile(r"\b(arrested|arrests?|detained|charged with|indicted|convicted|sentenced|jailed|imprisoned|suspects?|accused of)\b", re.I)
# 2) Personas acusadas/detenidas: no se publica (riesgo de nombres y presunción de inocencia).
ACUSA = re.compile(r"\b(detenid[oa]s?|detienen|detuvieron|arrestad[oa]s?|arrestan|arrest[oó]|apresad[oa]s?|apresan|"
                   r"capturad[oa]s?|capturan|imputad[oa]s?|acusad[oa]s?|sometid[oa]s? a la justicia|condenad[oa]s?|"
                   r"presos?|encarcelad[oa]s?|prisi[oó]n preventiva)\b", re.I)
# 3) Menores: solo se bloquean si aparecen junto a hechos de violencia, muerte o daño.
MENOR = re.compile(r"\b(menor(es)?|adolescentes?|ni[ñn][oa]s?|beb[eé]s?)\b", re.I)
DANO = re.compile(r"\b(muert\w*|muere\w*|falleci\w*|asesin\w*|herid\w*|accident\w*|ahog\w*|violen\w*|secuestr\w*|"
                  r"desaparec\w*|agred\w*|abus\w*|maltrat\w*|tiroteo|balead\w*)\b", re.I)


def sensible(txt):
    return bool(HARD.search(txt) or ACUSA.search(txt) or HARD_EN.search(txt) or ACUSA_EN.search(txt) or (MENOR.search(txt) and DANO.search(txt)))


PROMPT = """Eres editor de un resumen de noticias para el público dominicano general. Con base SOLO en los datos de las fuentes, escribe con tus propias palabras UNA noticia, SIEMPRE en español aunque la fuente esté en otro idioma:
- titular: máximo 10 palabras, claro, sin sensacionalismo.
- resumen: de 2 a 3 oraciones y máximo 70 palabras, lenguaje sencillo, sin copiar frases de las fuentes. Responde qué pasó, a quién afecta y cuándo, solo con datos de las fuentes.
- contexto: 1 oración con un antecedente o dato de fondo ESTABLE y verificable que ayude a entender la noticia (por ejemplo qué es una institución o un término). Si no estás seguro al 100%, deja "" (vacío). No agregues hechos nuevos sobre el suceso.
- pregunta: 1 pregunta corta, neutral y abierta para pensar con criterio sobre el tema (sin sesgo ni tono partidista, sin dar la respuesta).
- categoria: una de {cats}.
Reglas estrictas: incluye solo hechos que aparezcan en las fuentes; si las fuentes parecen hablar de hechos distintos, responde {{"omitir": true}}; si se contradicen, di "según [medio]" o omite el dato; sin opinión ni adjetivos de juicio; NO escribas nombres de personas investigadas, detenidas o acusadas de un delito; si es opinión, crimen, política partidista, farándula, religión, o no se entiende, responde {{"omitir": true}}.
Responde SOLO con JSON: {{"titular": "...", "resumen": "...", "contexto": "...", "pregunta": "...", "categoria": "..."}}

FUENTES:
{blocks}"""

STOP = set("para como pero este esta esto sobre entre desde hasta tras ante contra segun tambien cuando donde "
           "dijo dice anuncia anuncio tras sera fue son una unos unas del las los por con que sus mas muy "
           "ser han hay nuevo nueva".split())


def norm(s):
    return unicodedata.normalize("NFD", s.lower()).encode("ascii", "ignore").decode()


def toks(title):
    return {w for w in re.findall(r"[a-z0-9]{4,}", norm(title)) if w not in STOP}


def same_story(a, b):
    if not a or not b:
        return False
    sh = len(a & b)
    return sh >= 4 and sh / min(len(a), len(b)) >= 0.6


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def ask_claude(group):
    global MODEL
    """Devuelve ('ok', dict) | ('skip', None) si el contenido no se publica | ('err', None) si falló la API."""
    if not API_KEY:
        if DRY:
            return "ok", {"titular": group[0]["title"][:90], "resumen": "(prueba)", "contexto": "", "pregunta": "¿Qué opinas?", "categoria": "Nacional"}
        return "err", None
    blocks = "\n\n".join(f"[{c['src']}] Título: {c['title']}\nExtracto: {c['extract'][:500]}" for c in group)
    body = {"model": MODEL, "max_tokens": 700,
            "messages": [{"role": "user", "content": PROMPT.format(cats=", ".join(CATS), blocks=blocks)}]}
    for attempt in range(3):
        try:
            r = requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=60,
                              headers={"x-api-key": API_KEY, "anthropic-version": "2023-06-01"})
            if r.status_code in (400, 404) and "model" in r.text.lower() and body["model"] != FALLBACK:
                print("modelo no disponible, probando", FALLBACK, file=sys.stderr)
                body["model"] = MODEL = FALLBACK
                continue
            r.raise_for_status()
            m = re.search(r"\{.*\}", r.json()["content"][0]["text"], re.S)
            d = json.loads(m.group(0))
            if d.get("omitir"):
                return "skip", None
            if d.get("categoria") not in CATS:
                d["categoria"] = "Nacional"
            if sensible(" ".join(str(d.get(k, "")) for k in ("titular", "resumen", "contexto", "pregunta"))):
                return "skip", None
            return "ok", d
        except Exception as e:
            print("claude error:", e, file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return "err", None


def fetch_candidates(seen):
    out = []
    for f in CFG["feeds"]:
        try:
            resp = requests.get(f["url"], timeout=20, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
            resp.raise_for_status()
            p = feedparser.parse(resp.content)
            n = 0
            for e in p.entries[: CFG["per_feed"]]:
                link = e.get("link")
                if not link or not link.startswith(("http://", "https://")):
                    continue
                h = hashlib.sha1(link.encode()).hexdigest()[:16]
                if h in seen:
                    continue
                ts = e.get("published_parsed") or e.get("updated_parsed")
                out.append({"h": h, "src": f["name"], "reg": f.get("region", "local"), "link": link,
                            "title": strip_tags(e.get("title", "")), "extract": strip_tags(e.get("summary", "")),
                            "ts": time.mktime(ts) if ts else time.time()})
                n += 1
            print(f"{f['name']}: {n} nuevas ({len(p.entries)} en feed)", file=sys.stderr)
        except Exception as ex:
            print(f"feed falló {f['name']}: {ex}", file=sys.stderr)
    return out


def telegram(items):
    if not (TG_TOKEN and TG_CHAT):
        return
    for it in items:
        links = "\n".join(f"{html.escape(l['src'])}: {l['link']}" for l in it["links"])
        txt = f"<b>{html.escape(it['titular'])}</b>\n{html.escape(it['resumen'])}\n\n{links}"
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", timeout=30,
                          data={"chat_id": TG_CHAT, "text": txt, "parse_mode": "HTML",
                                "disable_web_page_preview": "true"})
            time.sleep(1.2)
        except Exception as e:
            print("telegram error:", e, file=sys.stderr)


def tarjeta(items):
    """PNG vertical 'Resumen del día' con los 5 titulares más recientes (para estado de WhatsApp, TikTok, IG)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return
    W, H = 1080, 1350
    im = Image.new("RGB", (W, H), "#0b3d91")
    d = ImageDraw.Draw(im)
    for y in range(H):  # degradado
        k = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 10 * k), int(61 + 40 * k), int(145 + 60 * k)))
    def font(sz, bold=True):
        for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",):
            try:
                return ImageFont.truetype(p, sz)
            except Exception:
                pass
        return ImageFont.load_default()
    d.text((70, 70), CFG["name"].upper(), fill="white", font=font(78))
    d.text((70, 165), "Resumen del día · " + dt.datetime.now(DR).strftime("%d/%m/%Y"), fill="#bcd2ff", font=font(38, False))
    y = 280
    for it in items[:5]:
        d.rounded_rectangle([60, y, W - 60, y + 190], 24, fill=(255, 255, 255))
        words, lines, cur = it["titular"].split(), [], ""
        for w in words:
            if d.textlength((cur + " " + w).strip(), font=font(40)) < W - 180:
                cur = (cur + " " + w).strip()
            else:
                lines.append(cur); cur = w
        lines.append(cur)
        d.text((90, y + 20), it["categoria"].upper(), fill="#0b3d91", font=font(26))
        for i, ln in enumerate(lines[:3]):
            d.text((90, y + 62 + i * 46), ln, fill="#111111", font=font(40))
        y += 215
    d.text((70, H - 80), (CFG.get("site_url") or "").replace("https://", "") or CFG["name"], fill="#bcd2ff", font=font(34))
    os.makedirs(OUT, exist_ok=True)
    im.save(os.path.join(OUT, "resumen.png"))


def render(items):
    cards = []
    for i, it in enumerate(items):
        iso = dt.datetime.fromtimestamp(it["ts"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cat = it["categoria"]
        btns = "".join(f'<a class="src" href="{html.escape(l["link"])}" target="_blank" rel="noopener nofollow">'
                       f'{html.escape(l["src"])} →</a>' for l in it["links"])
        cards.append(f"""<article class="{'hero' if i == 0 else ''}" data-cat="{html.escape(cat)}">
<div class="cover" style="background:linear-gradient(135deg,{GRAD.get(cat, GRAD['Nacional'])})"><span class="ico">{ICON.get(cat, '📰')}</span><span class="chip">{html.escape(cat)}{(' · ' + str(len(it['links'])) + ' medios') if len(it['links']) > 1 else ''}</span></div>
<div class="body"><time datetime="{iso}"></time>
<h2><a href="n/{it['id']}.html">{html.escape(it['titular'])}</a></h2>
<p>{html.escape(it['resumen'])}</p>
{('<p class="q">💭 ' + html.escape(it['pregunta']) + '</p>') if it.get('pregunta') else ''}
<div class="srcs"><span>Fuentes:</span>{btns}</div>
<button class="wa" data-t="{html.escape(it['titular'], quote=True)}">Compartir</button></div>
</article>""")
    chips = "".join(f'<button data-f="{c}">{ICON[c]} {c}</button>' for c in CATS)
    contacto = CFG.get("contacto", "")
    if contacto.startswith("http"):  # formulario: no expone ningún correo
        rect = f'<a href="{html.escape(contacto)}" target="_blank" rel="noopener">Solicitar una rectificación</a> (se atienden en 24 horas).'
    elif contacto:
        rect = f'Rectificaciones: <a href="mailto:{html.escape(contacto)}">{html.escape(contacto)}</a> (se atienden en 24 horas).'
    else:
        rect = ""
    tips = (f' · <a href="{html.escape(CFG["tips_url"])}" target="_blank" rel="noopener">Envía una pista</a>'
            if CFG.get("tips_url") else "")
    og = ""
    if CFG.get("site_url"):
        u = html.escape(CFG["site_url"].rstrip("/"))
        og = (f'<meta property="og:title" content="{html.escape(CFG["name"])}"><meta property="og:description" '
              f'content="{html.escape(CFG["tagline"])}"><meta property="og:image" content="{u}/resumen.png">'
              f'<meta name="twitter:card" content="summary_large_image">')
    page = f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(CFG['name'])} · {html.escape(CFG['tagline'])}</title>
<meta name="description" content="{html.escape(CFG['tagline'])}">{og}
<link rel="manifest" href="manifest.webmanifest"><meta name="theme-color" content="#0b3d91">
<link rel="icon" href="icon-192.png"><link rel="apple-touch-icon" href="icon-192.png">
<style>
:root{{--bg:#f1f4f9;--card:#fff;--tx:#111;--mu:#5b6573;--ac:#0b3d91;--chip:#e8ecf5}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0e1116;--card:#181c24;--tx:#f2f4f8;--mu:#9aa4b2;--ac:#7db0ff;--chip:#262c38}}}}
*{{box-sizing:border-box}}body{{margin:0;font:18px/1.45 system-ui,sans-serif;background:var(--bg);color:var(--tx)}}
header{{background:linear-gradient(135deg,#0b3d91,#1c6dd0);color:#fff;padding:20px 16px 16px;text-align:center}}
header h1{{margin:0;font-size:34px;letter-spacing:.5px}}.logo{{width:54px;height:54px;border-radius:50%;background:#fff;color:#0b3d91;font:800 22px system-ui;display:flex;align-items:center;justify-content:center;margin:0 auto 8px;box-shadow:0 0 0 4px #ffcc0099}}.fecha{{margin-top:8px;font-size:13px;opacity:.8}}.fecha::first-letter{{text-transform:uppercase}}header p{{margin:2px 0 0;opacity:.9;color:#fff}}
nav{{display:flex;gap:8px;overflow-x:auto;padding:10px 12px;background:var(--card);position:sticky;top:0;z-index:5;box-shadow:0 1px 4px #0003}}
nav button{{border:0;background:var(--chip);color:var(--tx);padding:8px 14px;border-radius:20px;font:600 15px system-ui;white-space:nowrap}}
nav button.on{{background:#0b3d91;color:#fff}}
main{{max-width:640px;margin:0 auto;padding:12px}}
article{{background:var(--card);border-radius:16px;overflow:hidden;margin:14px 0;box-shadow:0 2px 8px #0002}}
.cover{{height:92px;display:flex;align-items:center;justify-content:space-between;padding:0 18px;color:#fff}}
article.hero .cover{{height:150px}}.ico{{font-size:44px}}article.hero .ico{{font-size:70px}}
.chip{{background:#0004;padding:4px 12px;border-radius:12px;font-weight:700;font-size:14px}}
.body{{padding:12px 16px 16px}}time{{font-size:14px;color:var(--mu)}}
h2 a{{color:inherit;text-decoration:none}}h2 a:active{{color:var(--ac)}}article{{animation:in .5s ease both}}@keyframes in{{from{{opacity:0;transform:translateY(8px)}}to{{opacity:1;transform:none}}}}#up{{position:fixed;right:14px;bottom:18px;width:44px;height:44px;border-radius:50%;border:0;background:#0b3d91;color:#fff;font-size:20px;box-shadow:0 2px 8px #0005;display:none;z-index:9}}.wa:active,.src:active{{transform:scale(.97)}}
h2{{font-size:23px;line-height:1.22;margin:4px 0 8px}}article.hero h2{{font-size:27px}}
p{{margin:0 0 12px;color:var(--tx);opacity:.88}}
.srcs{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:15px;color:var(--mu);margin-bottom:12px}}
.src{{font-weight:700;color:var(--ac);text-decoration:none;background:var(--chip);padding:5px 12px;border-radius:14px}}
.q{{font-weight:600;color:var(--ac);opacity:1}}.wa{{width:100%;border:0;background:#1fa855;color:#fff;font:700 16px system-ui;padding:11px;border-radius:12px}}
footer{{text-align:center;color:var(--mu);font-size:14px;padding:20px 16px 50px}}footer a{{color:var(--ac)}}
</style></head><body>
<header><div class="logo">RD</div><h1>{html.escape(CFG['name'])}</h1><p>{html.escape(CFG['tagline'])}</p><div class="fecha" id="f"></div></header>
<nav><button data-f="" class="on">Todo</button>{chips}</nav>
<button id="up" aria-label="Subir">↑</button>
<main>{''.join(cards) if cards else '<p>Sin noticias aún.</p>'}</main>
<footer>Resúmenes redactados con apoyo de inteligencia artificial y filtros automáticos; cada noticia enlaza a los medios originales, a quienes pertenece el crédito. {rect}{tips}<br>Dirección: {html.escape(CFG.get('director', ''))} · <a href="acerca.html">Quiénes somos</a> · Actualizado: <span id="u"></span></footer>
<script>
function ago(d){{var s=(Date.now()-new Date(d))/1000;if(s<3600)return'hace '+Math.max(1,Math.round(s/60))+' min';if(s<86400)return'hace '+Math.round(s/3600)+' h';return'hace '+Math.round(s/86400)+' d'}}
document.querySelectorAll('time').forEach(function(t){{t.textContent=ago(t.dateTime)}});
document.getElementById('f').textContent=new Date().toLocaleDateString('es-DO',{{weekday:'long',day:'numeric',month:'long',year:'numeric'}});
document.getElementById('u').textContent=new Date({int(time.time()*1000)}).toLocaleString('es-DO');
document.querySelectorAll('nav button').forEach(function(b){{b.onclick=function(){{
document.querySelectorAll('nav button').forEach(function(x){{x.classList.remove('on')}});b.classList.add('on');
document.querySelectorAll('article').forEach(function(a){{a.style.display=(!b.dataset.f||a.dataset.cat===b.dataset.f)?'':'none'}})}}}});
document.querySelectorAll('.wa').forEach(function(b){{b.onclick=function(){{
var u=location.href.split('#')[0];if(navigator.share){{navigator.share({{title:b.dataset.t,url:u}}).catch(function(){{}})}}else{{window.open('https://wa.me/?text='+encodeURIComponent(b.dataset.t+' — '+u),'_blank')}}}}}});
var up=document.getElementById('up');window.addEventListener('scroll',function(){{up.style.display=scrollY>600?'block':'none'}});up.onclick=function(){{scrollTo({{top:0,behavior:'smooth'}})}};
if('serviceWorker' in navigator)navigator.serviceWorker.register('sw.js');
</script></body></html>"""
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(page)


def render_site(archive):
    """Páginas propias por noticia (indexables), mapa del sitio, robots, 'Quiénes somos' y datos estructurados."""
    base = (CFG.get("site_url") or "").rstrip("/")
    nd = os.path.join(OUT, "n")
    os.makedirs(nd, exist_ok=True)
    name, director = html.escape(CFG["name"]), html.escape(CFG.get("director", ""))
    contacto = CFG.get("contacto", "")
    rect = (f'<a href="{html.escape(contacto)}" rel="noopener">Solicitar una rectificación</a>' if contacto.startswith("http") else "")
    css = ("body{margin:0;font:19px/1.55 Georgia,serif;background:#f6f7fb;color:#111}main{max-width:680px;margin:0 auto;padding:18px}"
           "header a{color:#0b3d91;font:700 15px system-ui;text-decoration:none}h1{font:800 30px/1.2 system-ui;margin:10px 0}"
           ".meta{font:14px system-ui;color:#5b6573}.q{font:700 19px system-ui;color:#0b3d91;border-left:4px solid #ffcc00;padding-left:12px}"
           ".src a{display:inline-block;margin:4px 6px 4px 0;padding:6px 12px;border-radius:14px;background:#e8ecf5;color:#0b3d91;font:700 15px system-ui;text-decoration:none}"
           "footer{font:14px system-ui;color:#5b6573;padding:24px 18px;text-align:center}footer a{color:#0b3d91}")
    def shell(title, desc, canon, body, jsonld=""):
        return (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>{html.escape(title)}</title><meta name="description" content="{html.escape(desc)}">'
                f'{("<link rel=canonical href=" + chr(34) + canon + chr(34) + ">") if canon else ""}'
                f'<meta property="og:title" content="{html.escape(title)}"><meta property="og:description" content="{html.escape(desc)}">'
                f'<meta property="og:locale" content="es_DO"><style>{css}</style>{jsonld}</head><body><main><header><a href="{base or ".."}/">← {name}</a></header>{body}</main>'
                f'<footer>{name} · Dirección: {director} · <a href="{base}/acerca.html">Quiénes somos</a> · {rect}</footer></body></html>')
    urls = [base + "/", base + "/acerca.html"]
    for it in archive:
        iso = dt.datetime.fromtimestamp(it["ts"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        url = f"{base}/n/{it['id']}.html"
        srcs = "".join(f'<a href="{html.escape(l["link"])}" target="_blank" rel="noopener nofollow">{html.escape(l["src"])} →</a>' for l in it["links"])
        ctx = f'<h2 style="font:700 18px system-ui">Contexto</h2><p>{html.escape(it["contexto"])}</p>' if it.get("contexto") else ""
        q = f'<p class="q">Para pensar: {html.escape(it["pregunta"])}</p>' if it.get("pregunta") else ""
        body = (f'<p class="meta">{html.escape(it["categoria"])} · <time datetime="{iso}">{iso[:10]}</time></p><h1>{html.escape(it["titular"])}</h1>'
                f'<p>{html.escape(it["resumen"])}</p>{ctx}{q}<p class="src"><span class="meta">Fuentes originales:</span><br>{srcs}</p>')
        ld = {"@context": "https://schema.org", "@type": "NewsArticle", "headline": it["titular"][:110], "description": it["resumen"],
              "datePublished": iso, "dateModified": iso, "inLanguage": "es-DO", "articleSection": it["categoria"],
              "mainEntityOfPage": url, "author": {"@type": "Organization", "name": CFG["name"]},
              "publisher": {"@type": "Organization", "name": CFG["name"], "url": base + "/"},
              "isBasedOn": [l["link"] for l in it["links"]]}
        page = shell(f'{it["titular"]} · {CFG["name"]}', it["resumen"][:155], url, body,
                     '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + "</script>")
        open(os.path.join(nd, it["id"] + ".html"), "w", encoding="utf-8").write(page)
        urls.append((url, iso[:10]))
    acerca = (f'<h1>Quiénes somos</h1><p><b>{name}</b> es un resumen diario de noticias dominicanas e internacionales, redactado con apoyo de '
              f'inteligencia artificial y revisado con filtros automáticos. Cada noticia lleva un resumen propio, un dato de contexto y una pregunta '
              f'para pensar con criterio, y enlaza siempre a los medios originales, a quienes pertenece el crédito.</p>'
              f'<p><b>Dirección:</b> {director}.</p><p><b>Qué no publicamos:</b> política partidista, farándula, religión, nombres de personas acusadas, '
              f'ni contenido sobre menores o hechos sensibles.</p><p><b>Rectificaciones:</b> {rect or "disponible en el pie de página"}. Se atienden en 24 horas.</p>')
    open(os.path.join(OUT, "acerca.html"), "w", encoding="utf-8").write(
        shell(f"Quiénes somos · {CFG['name']}", f"Qué es {CFG['name']}, quién lo dirige y cómo trabaja.", base + "/acerca.html", acerca))
    if base:
        sm = ['<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
        for u in urls:
            if isinstance(u, str):
                sm.append(f"<url><loc>{u}</loc></url>")
            else:
                sm.append(f"<url><loc>{u[0]}</loc><lastmod>{u[1]}</lastmod></url>")
        sm.append("</urlset>")
        open(os.path.join(OUT, "sitemap.xml"), "w", encoding="utf-8").write("".join(sm))
        open(os.path.join(OUT, "robots.txt"), "w").write(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")


def main():
    if not API_KEY and not DRY:
        sys.exit("ERROR: falta ANTHROPIC_API_KEY (secreto del repositorio). No se publicó nada.")
    if not CFG.get("contacto") and not DRY:
        sys.exit('ERROR: falta "contacto" en config.json (correo de rectificaciones). No se publicó nada.')
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    items = json.load(open(DATA, encoding="utf-8")) if os.path.exists(DATA) else []
    skipped = set(json.load(open(SKIP))) if os.path.exists(SKIP) else set()
    seen = set(skipped)
    for it in items:
        seen |= set(it.get("hs", []))

    cands = fetch_candidates(seen)
    cands.sort(key=lambda x: x["ts"], reverse=True)

    clean = []
    for c in cands:
        if sensible(c["title"] + " " + c["extract"]):
            skipped.add(c["h"])
        else:
            clean.append(c)

    # Si la historia ya está publicada, se marca como vista (no se agregan enlaces sin re-resumir).
    rest = []
    for c in clean:
        t = toks(c["title"])
        hit = next((it for it in items if same_story(t, set(it.get("toks", [])))), None)
        if hit:
            hit.setdefault("hs", []).append(c["h"])
        else:
            rest.append(c)

    groups = []
    for c in rest:
        t = toks(c["title"])
        for g in groups:
            if same_story(t, g["t"]) and all(m["src"] != c["src"] for m in g["m"]):
                g["m"].append(c); g["t"] |= t
                break
        else:
            groups.append({"t": t, "m": [c]})
    groups.sort(key=lambda g: (-len(g["m"]), -max(m["ts"] for m in g["m"])))

    fresh, errs, tried = [], 0, 0
    boot = len(items) < 15  # primera corrida: llenar la página de una vez
    quota = {"local": CFG.get("quota_local", 8) * (2 if boot else 1), "mundo": CFG.get("quota_mundo", 6) * (2 if boot else 1)}
    limit = CFG["new_per_run"] + (12 if boot else 0)
    for g in groups:
        if len(fresh) >= limit:
            break
        reg = "local" if any(x["reg"] == "local" for x in g["m"]) else "mundo"
        if quota[reg] <= 0:
            continue
        m = g["m"][:3]
        tried += 1
        status, r = ask_claude(m)
        if status == "err":
            errs += 1
            if errs >= 3 and not fresh:
                break  # la API no responde: no seguir quemando intentos
            continue  # NO se marca como visto: se reintenta en la próxima corrida
        if status == "skip":
            skipped |= {x["h"] for x in g["m"]}
            continue
        quota[reg] -= 1
        fresh.append({"id": g["m"][0]["h"], "contexto": (r.get("contexto") or "").strip(), "pregunta": (r.get("pregunta") or "").strip(),
                      "hs": [x["h"] for x in g["m"]], "toks": sorted(g["t"]), "ts": max(x["ts"] for x in m),
                      "titular": r["titular"].strip(), "resumen": r.get("resumen", "").strip(),
                      "categoria": r["categoria"],
                      "links": [{"src": x["src"], "link": x["link"]} for x in m]})

    for it in items:
        it.setdefault("id", (it.get("hs") or [hashlib.sha1(it["titular"].encode()).hexdigest()[:16]])[0])
    allitems = sorted(fresh + items, key=lambda x: x["ts"], reverse=True)
    items = allitems[: CFG["max_items_site"]]
    ARCH = os.path.join(ROOT, "data", "archive.json")
    arch = {a["id"]: a for a in (json.load(open(ARCH, encoding="utf-8")) if os.path.exists(ARCH) else [])}
    for a in allitems:
        arch[a["id"]] = a
    archive = sorted(arch.values(), key=lambda x: x["ts"], reverse=True)[:3000]
    json.dump(archive, open(ARCH, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(items, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(sorted(skipped)[-3000:], open(SKIP, "w"))
    open(os.path.join(ROOT, "data", "heartbeat.txt"), "w").write(dt.date.today().strftime("%G-W%V"))
    render(items)
    render_site(archive)
    hoy = dt.datetime.now(DR)
    marca = os.path.join(ROOT, "data", "card_date.txt")
    ya = open(marca).read().strip() if os.path.exists(marca) else ""
    if DRY or (hoy.hour >= 7 and ya != hoy.strftime("%Y-%m-%d")):  # una tarjeta por día, después de las 7 a. m. RD
        tarjeta(items)
        open(marca, "w").write(hoy.strftime("%Y-%m-%d"))
    telegram(list(reversed(fresh)))
    print(f"OK: {len(fresh)} nuevas, {len(items)} en sitio, {errs} errores de API", file=sys.stderr)
    if tried and errs == tried:
        sys.exit("ERROR: todas las llamadas a la API fallaron (clave, modelo o límite de gasto). Workflow en rojo.")


if __name__ == "__main__":
    main()
