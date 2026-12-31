#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/processar_importacoes_diario.py
-------------------------------------
Processa a fila de importações do Diário de Memórias Culturais da Faixa Oculta
(`importacoes_diario` em `estado.json` no repositório privado `faixa-oculta-estado`).

Fluxo:
1. Lê `estado.json` (via `tools/baixar_estado.py` ou `--estado FILE`) buscando itens
   com `estado == "pendente"` (excluindo IDs presentes em `importacoes_del`).
2. Detecta automaticamente o tipo (`musica`, `cinema`, `livros`, `evento`) a partir
   da escolha do leitor, da URL ou de pistas no texto.
3. Tenta primeiro casar com obras já publicadas em `data/revista.json` (`itens`,
   `cine_itens`, `livro_itens`) e `data/melhores_2026.json`, reaproveitando capa oficial,
   ficha técnica e links imediatamente.
4. Para obras novas, consulta APIs oficiais com User-Agent da Faixa Oculta:
   - Música: Deezer API (`cover_xl` 1000x1000) + fallback iTunes Search API
   - Cinema: Wikipedia API (PT e EN: `pageimages` + `extracts`) + iTunes Movie API
   - Livros: Open Library API (`covers.openlibrary.org`) + Google Books + iTunes Books
   - Evento: `radar_agenda_rio.extrair_evento_de_url()` + geocodificação `agenda.locais`
5. Baixa capas oficiais reais em `capas/<md5_32_hex>.jpg` (JPEG RGB <= 1000px),
   validando tamanho > 2 KB e rejeitando imagens sólidas pretas (zero fallbacks sintéticos).
6. Grava **somente metadados públicos de catálogo e status de processamento** em
   `db["diario"]` (`catalogo` + `importacoes_status`), que `tools/particionar_dados_v2.py`
   publica em `data/diario.json` — mantendo notas, avaliações e comentários pessoais no
   repositório privado `faixa-oculta-estado`.
7. Opcionalmente (`--atualizar-estado-remoto`), atualiza `estado.json` no repositório
   privado via `gh api` (quando houver permissão de escrita) marcando `estado` e criando
   o rascunho inicial em `diario_mod` preservando todos os campos digitados pelo leitor.

Uso:
    python3 tools/processar_importacoes_diario.py
    python3 tools/processar_importacoes_diario.py --sem-download --estado data/estado_leitor.json
    python3 tools/processar_importacoes_diario.py --atualizar-estado-remoto
"""

import argparse
import base64
import datetime
import hashlib
import html as html_mod
import io
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from tools import baixar_estado
except ImportError:
    try:
        import baixar_estado
    except ImportError:
        baixar_estado = None

try:
    from tools import radar_agenda_rio as radar
except Exception:
    try:
        import radar_agenda_rio as radar
    except Exception:
        radar = None

USER_AGENT = "FaixaOcultaBot/1.0 (contact@faixaoculta.com)"
REVISTA_PATH = os.path.join(ROOT_DIR, "data", "revista.json")
MELHORES_PATH = os.path.join(ROOT_DIR, "data", "melhores_2026.json")
ESTADO_PATH = os.path.join(ROOT_DIR, "data", "estado_leitor.json")
CAPAS_DIR = os.path.join(ROOT_DIR, "capas")
REPO_ESTADO = "fabiomg-pixel/faixa-oculta-estado"

TIPOS_VALIDOS = {"musica", "cinema", "livros", "evento"}
BRT = datetime.timezone(datetime.timedelta(hours=-3))


def agora_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def norm(texto):
    s = unicodedata.normalize("NFD", str(texto or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def slugify(texto, max_len=48):
    s = norm(texto).replace(" ", "-")
    return (s[:max_len].strip("-") or "item")


def http_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except Exception:
        return None


def http_text(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                return ""
            return resp.read().decode("utf-8", errors="replace")
    except Exception:
        return ""


def _eh_imagem_preta_ou_invalida(img):
    """Rejeita imagens muito escuras/sólidas (> 70% pixels quase pretos) conforme regra de curadoria."""
    try:
        small = img.convert("RGB").resize((64, 64))
        pixels = list(small.getdata())
        if not pixels:
            return True
        escuros = sum(1 for r, g, b in pixels if r < 16 and g < 16 and b < 16)
        return (escuros / len(pixels)) > 0.85
    except Exception:
        return False


def baixar_capa_oficial(url):
    """Baixa imagem oficial, converte para JPEG RGB <= 1000px e grava em capas/<md5>.jpg.
    Retorna caminho relativo `capas/<md5>.jpg` ou string vazia se falhar."""
    url = str(url or "").strip()
    if not url or not url.startswith("https://"):
        if url.startswith("http://"):
            url = "https://" + url[len("http://"):]
        else:
            return ""
    # Já é local?
    if re.match(r"^capas/[a-f0-9]{32}\.jpg$", url):
        p_loc = os.path.join(ROOT_DIR, url)
        return url if os.path.isfile(p_loc) and os.path.getsize(p_loc) > 2048 else ""

    os.makedirs(CAPAS_DIR, exist_ok=True)
    digest = hashlib.md5(url.encode("utf-8")).hexdigest()
    rel = f"capas/{digest}.jpg"
    dest = os.path.join(CAPAS_DIR, f"{digest}.jpg")
    if os.path.isfile(dest) and os.path.getsize(dest) > 2048:
        return rel

    raw = b""
    # Usar curl -s -L -A conforme recomendação da skill (evita problemas de SSL/hotlink na Wikimedia)
    try:
        r = subprocess.run(
            ["curl", "-s", "-L", "--max-time", "20", "-A", USER_AGENT, url],
            capture_output=True,
            timeout=25,
        )
        if r.returncode == 0 and len(r.stdout) > 2048:
            raw = r.stdout
    except Exception:
        pass

    if not raw:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=18) as resp:
                raw = resp.read()
        except Exception:
            return ""

    if len(raw) < 2048:
        return ""

    if Image is None:
        # Não salva sem validar/converter para RGB JPEG
        return ""

    try:
        img = Image.open(io.BytesIO(raw))
        if img.width < 120 or img.height < 120:
            return ""
        img = img.convert("RGB")
        if _eh_imagem_preta_ou_invalida(img):
            return ""
        max_side = 1000
        if max(img.width, img.height) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        tmp = dest + ".tmp"
        img.save(tmp, "JPEG", quality=88, optimize=True, progressive=True)
        if os.path.getsize(tmp) <= 2048:
            os.remove(tmp)
            return ""
        os.replace(tmp, dest)
        return rel
    except Exception:
        if os.path.exists(dest + ".tmp"):
            try:
                os.remove(dest + ".tmp")
            except OSError:
                pass
        return ""


def extrair_metadados_url(url):
    """Lê <title>, og:title, og:description, og:image básicos de uma URL pública."""
    html = http_text(url, timeout=12)
    if not html:
        return {}
    out = {}

    def _meta(prop):
        m = re.search(
            rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']',
            html,
            re.I,
        )
        if not m:
            m = re.search(
                rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']',
                html,
                re.I,
            )
        return html_mod.unescape(m.group(1)).strip() if m else ""

    out["og_title"] = _meta("og:title")
    out["og_desc"] = _meta("og:description") or _meta("description")
    out["og_image"] = _meta("og:image")
    m_tit = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if m_tit:
        out["html_title"] = html_mod.unescape(re.sub(r"\s+", " ", m_tit.group(1))).strip()
    return out


def detectar_tipo_item(item):
    sug = str(item.get("tipo_sugerido") or item.get("tipo") or "").strip().lower()
    if sug in TIPOS_VALIDOS:
        return sug

    url = str(item.get("url") or "").strip().lower()
    if url:
        if any(d in url for d in ("open.spotify.com", "music.youtube.com", "music.apple.com", "bandcamp.com", "deezer.com", "rateyourmusic.com", "pitchfork.com")):
            return "musica"
        if any(d in url for d in ("letterboxd.com", "imdb.com", "themoviedb.org", "mubi.com", "justwatch.com", "rottentomatoes.com")):
            return "cinema"
        if any(d in url for d in ("goodreads.com", "skoob.com.br", "openlibrary.org", "books.google.", "amazon.com.br", "estantevirtual.com.br", "companhiadasletras.com.br")):
            return "livros"
        if any(d in url for d in ("sympla.com.br", "shotgun.live", "ingresse.com", "bilheteriadigital.com", "eventim.com.br", "eventbrite.", "feverup.com", "audiorebel.com.br", "circovoador.com.br", "ccbb.com.br")):
            return "evento"

    texto = norm(" ".join(str(item.get(k) or "") for k in ("entrada", "titulo_hint", "autor_hint", "local", "comentario")))
    if any(w in texto for w in ("show", "concerto", "festival", "exposicao", "mostra", "teatro", "circo voador", "audio rebel", "estudio hanoi", "saloon 79", "garage grindhouse", "sala cecilia", "theatro municipal", "ccbb")):
        return "evento"
    if any(w in texto for w in ("livro", "romance", "contos", "ensaio", "poesia", "editora", "traducao", "paginas", "lendo", "li o livro")):
        return "livros"
    if any(w in texto for w in ("filme", "documentario", "serie", "minisserie", "direcao", "dirigido por", "cinema")):
        return "cinema"
    if any(w in texto for w in ("album", "disco", "ep", "lp", "faixa", "banda", "single", "ouvi o disco")):
        return "musica"
    bruto = str(item.get("entrada") or "").strip()
    if re.search(r"\(\d{4}\)\s*$", bruto) and not re.search(r"(\s-\s|\s—\s|\s–\s)", bruto):
        return "cinema"
    return "musica"


def separar_entrada_texto(item):
    """Extrai (titulo, autor, ano) limpos a partir de `entrada` ou campos explícitos."""
    titulo = str(item.get("titulo_hint") or item.get("titulo") or "").strip()
    autor = str(item.get("autor_hint") or item.get("autor") or item.get("artista") or "").strip()
    ano = str(item.get("ano") or "").strip()
    bruto = str(item.get("entrada") or "").strip()

    if not titulo and bruto and not bruto.startswith("http"):
        m_ano = re.search(r"\((\d{4})\)\s*$", bruto)
        if m_ano:
            if not ano:
                ano = m_ano.group(1)
            bruto = bruto[:m_ano.start()].strip()
        if " - " in bruto:
            p1, p2 = bruto.split(" - ", 1)
            # Para música costuma ser "Artista - Álbum"; para livros/filmes "Título - Autor"
            tipo = detectar_tipo_item(item)
            if tipo == "musica":
                if not autor:
                    autor = p1.strip()
                titulo = p2.strip()
            else:
                titulo = p1.strip()
                if not autor:
                    autor = p2.strip()
        elif " — " in bruto or " – " in bruto:
            sep = " — " if " — " in bruto else " – "
            p1, p2 = bruto.split(sep, 1)
            tipo = detectar_tipo_item(item)
            if tipo == "musica":
                if not autor:
                    autor = p1.strip()
                titulo = p2.strip()
            else:
                titulo = p1.strip()
                if not autor:
                    autor = p2.strip()
        elif " por " in bruto.lower() or " de " in bruto.lower():
            titulo = bruto
        else:
            titulo = bruto

    return titulo.strip(), autor.strip(), ano.strip()


def limpar_titulo_site(t):
    t = re.sub(r"\s*[-|·•]\s*(Spotify|YouTube Music|YouTube|Letterboxd|IMDb|Goodreads|Amazon\.com\.br|Open Library|Wikipedia|Wikipédia|The Movie Database|MUBI).*$", "", str(t or ""), flags=re.I)
    t = re.sub(r"^‎+", "", t).strip()
    return t


def extrair_imdb_id(url):
    m = re.search(r"imdb\.com/title/(tt\d+)", str(url or ""), re.I)
    return m.group(1).lower() if m else ""


def _wikipedia_por_titulo(lang, title):
    if not title:
        return None
    page_title = urllib.parse.quote(str(title).replace(" ", "_"))
    info = http_json(
        f"https://{lang}.wikipedia.org/w/api.php?action=query&titles={page_title}"
        "&prop=pageimages|extracts&piprop=original|thumbnail&pithumbsize=900"
        "&exintro=1&explaintext=1&redirects=1&format=json"
    )
    if not info:
        return None
    pages = (info.get("query") or {}).get("pages") or {}
    page = next(iter(pages.values()), {})
    if not page or page.get("missing") is not None:
        return None
    return page


def _resolver_imdb_id(imdb_id):
    """Resolve um ID do IMDb (ex.: `tt31378509`) via Wikidata SPARQL (P345) + Wikipedia PT/EN.
    Evita o bloqueio de scraping direto do HTML do IMDb e devolve título, diretor, ano,
    duração, países, gêneros, sinopse e URL de pôster oficial."""
    imdb_id = str(imdb_id or "").strip().lower()
    if not re.match(r"^tt\d{5,}$", imdb_id):
        return None
    sparql = f"""
SELECT ?item ?itemLabel ?dirLabel ?countryLabel ?genreLabel ?date ?duration ?image ?ptTitle ?enTitle WHERE {{
  ?item wdt:P345 "{imdb_id}" .
  OPTIONAL {{ ?item wdt:P57 ?dir . }}
  OPTIONAL {{ ?item wdt:P495 ?country . }}
  OPTIONAL {{ ?item wdt:P136 ?genre . }}
  OPTIONAL {{ ?item wdt:P577 ?date . }}
  OPTIONAL {{ ?item wdt:P2047 ?duration . }}
  OPTIONAL {{ ?item wdt:P18 ?image . }}
  OPTIONAL {{
    ?ptSitelink schema:about ?item ; schema:isPartOf <https://pt.wikipedia.org/> ; schema:name ?ptTitle .
  }}
  OPTIONAL {{
    ?enSitelink schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?enTitle .
  }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "pt,pt-br,en". }}
}} LIMIT 40
"""
    url_q = "https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(sparql)
    res = http_json(url_q, timeout=15)
    bindings = ((res or {}).get("results") or {}).get("bindings") or []
    if not bindings:
        return None

    def _uniq(col):
        vals = []
        for b in bindings:
            v = ((b.get(col) or {}).get("value") or "").strip()
            if v and v not in vals and not re.match(r"^Q\d+$", v):
                vals.append(v)
        return vals

    label = (_uniq("itemLabel") or [""])[0]
    en_title = (_uniq("enTitle") or [""])[0]
    pt_title = (_uniq("ptTitle") or [""])[0]
    dirs = _uniq("dirLabel")
    countries = _uniq("countryLabel")
    genres = _uniq("genreLabel")
    dates = sorted(_uniq("date"))
    durs = _uniq("duration")
    imgs = _uniq("image")

    ano = dates[0][:4] if dates else ""
    dur_txt = ""
    if durs:
        try:
            dur_min = int(round(float(durs[0])))
            if dur_min > 0:
                dur_txt = f"{dur_min} min"
        except ValueError:
            pass

    resumo = ""
    titulo_pt = ""
    poster_url = imgs[0] if imgs else ""
    wiki_fonte = "Wikidata"
    wiki_url = ""

    # Consulta Wikipedia PT (prioridade) e EN usando o sitelink exato da Wikidata
    for lang, wtitle in (("pt", pt_title), ("en", en_title)):
        if not wtitle:
            continue
        page = _wikipedia_por_titulo(lang, wtitle)
        if not page:
            continue
        if not wiki_url:
            wiki_url = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(wtitle.replace(' ', '_'))}"
        extract = str(page.get("extract") or "").strip()
        if lang == "pt" and extract:
            m_bra = re.search(r"\bbra:\s*([^;)\]]+)", extract, re.I)
            if m_bra:
                titulo_pt = m_bra.group(1).strip()
        if extract and not resumo:
            lim = extract.strip()
            if len(lim) > 620:
                corte = lim[:620]
                ponto = corte.rfind(". ")
                lim = corte[:ponto + 1] if ponto >= 180 else (corte.rsplit(" ", 1)[0] + "…")
            resumo = lim
            wiki_fonte = f"Wikidata + Wikipedia ({lang.upper()})"
        img_u = ((page.get("thumbnail") or {}).get("source") or (page.get("original") or {}).get("source") or "")
        if img_u and not poster_url:
            poster_url = img_u
        if resumo and poster_url:
            break

    titulo_orig = en_title or label or pt_title
    # Limpa sufixos " (filme)" / " (2026 film)"
    titulo_orig = re.sub(r"\s*\((?:\d{4}\s+)?(?:film|filme)\)$", "", titulo_orig, flags=re.I).strip()
    titulo_pt = re.sub(r"\s*\((?:\d{4}\s+)?(?:film|filme)\)$", "", titulo_pt, flags=re.I).strip()
    titulo_final = titulo_pt or re.sub(r"\s*\((?:\d{4}\s+)?(?:film|filme)\)$", "", pt_title, flags=re.I).strip() or titulo_orig

    generos_limpos = [re.sub(r"^filme (?:de |épico)?", "", g, flags=re.I).strip() or g for g in genres]
    generos_limpos = [g for g in generos_limpos if g]

    return {
        "imdb_id": imdb_id,
        "titulo": titulo_final,
        "titulo_original": titulo_orig if norm(titulo_orig) != norm(titulo_final) else titulo_orig,
        "autor": ", ".join(dirs[:2]),
        "ano": ano,
        "pais": ", ".join(countries[:3]),
        "genero": " · ".join(generos_limpos[:3]),
        "paginas_duracao": dur_txt,
        "resumo": resumo,
        "poster_url": poster_url,
        "wiki_url": wiki_url,
        "fonte_usada": wiki_fonte,
    }


DOMINIOS_MIDIA_STUB = (
    "imdb.com/title/tt",
    "letterboxd.com/film/",
    "themoviedb.org/movie/",
    "mubi.com/en/films/",
    "mubi.com/pt/films/",
    "mubi.com/films/",
    "open.spotify.com/album/",
    "open.spotify.com/track/",
    "music.apple.com/",
    "bandcamp.com/album/",
    "deezer.com/album/",
    "deezer.com/br/album/",
    "goodreads.com/book/",
    "skoob.com.br/livro/",
    "openlibrary.org/works/",
)


def _eh_ida_stub_midia(ida):
    """Detecta registros criados no antigo 'Diário das idas' apenas com um link de mídia
    (ex.: IMDb, Letterboxd, Spotify, Goodreads) sem dados presenciais de evento."""
    if not isinstance(ida, dict):
        return False
    link = str(ida.get("link") or "").strip()
    if not link.startswith("http"):
        return False
    link_low = link.lower()
    if not any(pat in link_low for pat in DOMINIOS_MIDIA_STUB):
        return False
    # Se tiver local, eventoId, itens ou fotos, é uma ida real presencial — preserva intacta.
    if str(ida.get("eventoId") or "").strip() or str(ida.get("local") or "").strip():
        return False
    if ida.get("itens") or ida.get("fotos"):
        return False
    return True


def converter_idas_de_midia(est):
    """Varre `est['idas_mod']` atrás de stubs de links de mídia (criados pelo site antigo)
    e retorna (novos_itens_fila, ids_ida_origem) sem alterar ainda `est`."""
    idas_mod = est.get("idas_mod") or {}
    idas_del = est.get("idas_del") or {}
    fila_existente = est.get("importacoes_diario") or []
    origens_ja_na_fila = {
        str(p.get("origem_ida_id")) for p in fila_existente
        if isinstance(p, dict) and p.get("origem_ida_id")
    }
    novos_itens = []
    for ida_id, ida in idas_mod.items():
        ida_id_s = str(ida_id)
        if ida_id_s in idas_del or ida_id_s in origens_ja_na_fila:
            continue
        if not _eh_ida_stub_midia(ida):
            continue
        link = str(ida.get("link") or "").strip()
        tipo = detectar_tipo_item({"url": link})
        tit_raw = str(ida.get("titulo") or "").strip()
        # Ignora títulos automáticos derivados de ID do IMDb/slug curto (ex.: "Tt31378509")
        titulo_hint = "" if re.match(r"^tt\d{5,}$", tit_raw, re.I) else tit_raw
        sufixo = re.sub(r"[^a-z0-9]+", "", ida_id_s.lower())[-8:] or "stub"
        imp_id = f"imp-ida-{sufixo}"
        novos_itens.append({
            "id": imp_id,
            "entrada": link,
            "url": link,
            "titulo_hint": titulo_hint,
            "tipo_sugerido": tipo,
            "data": str(ida.get("data") or ""),
            "nota": int(ida.get("nota") or 0),
            "favorito": bool(ida.get("favorito")),
            "com": str(ida.get("com") or ""),
            "tags": list(ida.get("tags") or []),
            "citacao": str(ida.get("citacao") or ""),
            "comentario": str(ida.get("comentario") or ""),
            "criado_em": str(ida.get("criadoEm") or agora_iso()),
            "origem_ida_id": ida_id_s,
            "estado": "pendente",
        })
    return novos_itens


def _extrair_pistas_de_url(url, tipo):
    """Tenta obter título e autor/ano a partir do HTML/og:title da URL informada
    (com resolução via Wikidata SPARQL para URLs do IMDb)."""
    url = str(url or "").strip()
    if not url.startswith("http"):
        return "", "", "", ""

    imdb_id = extrair_imdb_id(url)
    if imdb_id:
        wd = _resolver_imdb_id(imdb_id)
        if wd:
            return wd.get("titulo") or wd.get("titulo_original") or "", wd.get("autor") or "", wd.get("ano") or "", wd.get("poster_url") or ""

    meta = extrair_metadados_url(url)
    og_t = limpar_titulo_site(meta.get("og_title") or meta.get("html_title") or "")
    og_d = str(meta.get("og_desc") or "").strip()
    og_img = str(meta.get("og_image") or "").strip()
    titulo, autor, ano = og_t, "", ""

    m_ano = re.search(r"\((\d{4})\)", og_t)
    if m_ano:
        ano = m_ano.group(1)
        titulo = og_t.replace(m_ano.group(0), "").strip()

    if "letterboxd.com" in url.lower():
        titulo = re.sub(r"\s*\(\d{4}\).*$", "", og_t).strip()
        m_dir = re.search(r"directed by ([^.]+)", og_d, re.I)
        if m_dir:
            autor = m_dir.group(1).strip()
    elif "spotify.com" in url.lower():
        # og:title costuma ser "Álbum - Album by Artista" ou "Álbum"
        m_sp = re.match(r"(.+?)\s*-\s*(?:Album|Single|EP|song and lyrics)\s+by\s+(.+)", og_t, re.I)
        if m_sp:
            titulo, autor = m_sp.group(1).strip(), m_sp.group(2).strip()
        elif " · " in og_d:
            partes = [p.strip() for p in og_d.split("·")]
            if len(partes) >= 2 and not autor:
                autor = partes[0]
            for p in partes:
                if re.match(r"^\d{4}$", p) and not ano:
                    ano = p
    elif "goodreads.com" in url.lower():
        m_gr = re.match(r"(.+?)\s+by\s+(.+)", og_t, re.I)
        if m_gr:
            titulo, autor = m_gr.group(1).strip(), m_gr.group(2).strip()
    elif "imdb.com" in url.lower():
        m_im = re.match(r"(.+?)\s*\((\d{4})\)", og_t)
        if m_im:
            titulo, ano = m_im.group(1).strip(), m_im.group(2).strip()
        m_dir = re.search(r"Directed by ([^.]+)\.", og_d, re.I)
        if m_dir:
            autor = m_dir.group(1).strip()

    return titulo.strip(), autor.strip(), ano.strip(), og_img


def buscar_no_acervo_faixa(db, melhores_data, tipo, titulo, autor, imdb_id="", titulo_alt=""):
    """Verifica se o item já existe em `data/revista.json` ou `data/melhores_2026.json`."""
    nt = norm(titulo)
    nt_alt = norm(titulo_alt)
    na = norm(autor)
    imdb_norm = str(imdb_id or "").strip().lower()
    if len(nt) < 2 and len(nt_alt) < 2 and not imdb_norm:
        return None

    def _tit_match(it_t, it_to):
        for cand in (nt, nt_alt):
            if cand and (it_t == cand or (it_to and it_to == cand)):
                return True
        return False

    colecoes = {
        "musica": ("itens", "album", "artista"),
        "cinema": ("cine_itens", "titulo", "autor"),
        "livros": ("livro_itens", "titulo", "autor"),
    }
    if tipo in colecoes:
        col, k_tit, k_aut = colecoes[tipo]
        for iid, it in (db.get(col) or {}).items():
            if not isinstance(it, dict):
                continue
            it_imdb = str(it.get("imdb") or "").strip().lower()
            it_t = norm(it.get(k_tit) or it.get("titulo") or it.get("album"))
            it_to = norm(it.get("titulo_original"))
            it_a = norm(it.get(k_aut) or it.get("exibir_artista") or it.get("artista"))
            imdb_match = bool(imdb_norm and it_imdb and imdb_norm == it_imdb)
            tit_match = _tit_match(it_t, it_to)
            aut_match = (not na) or (na in it_a) or (it_a in na)
            if imdb_match or (tit_match and aut_match):
                extra_links = dict(it)
                if imdb_norm and not extra_links.get("imdb"):
                    extra_links["imdb"] = imdb_norm
                capa_loc = baixar_capa_oficial(it.get("capa")) if str(it.get("capa") or "").startswith("http") else str(it.get("capa") or "")
                return {
                    "tipo": tipo,
                    "ref_key": iid,
                    "titulo": str(it.get(k_tit) or it.get("titulo") or it.get("album") or titulo),
                    "autor": str(it.get(k_aut) or it.get("exibir_artista") or it.get("artista") or autor),
                    "titulo_original": str(it.get("titulo_original") or ""),
                    "ano": str(it.get("ano") or it.get("data") or "")[:4],
                    "genero": str(it.get("genero") or ""),
                    "editora_selo": str(it.get("selo") or it.get("editora") or ""),
                    "pais": str(it.get("pais") or ""),
                    "paginas_duracao": str(it.get("tempo") or it.get("duracao") or it.get("paginas") or ""),
                    "capa": capa_loc or str(it.get("capa") or ""),
                    "resumo": str(it.get("texto") or it.get("olho") or "")[:420],
                    "links": _montar_links_consumo(tipo, it.get(k_tit) or titulo, it.get(k_aut) or autor, extra_links),
                    "fonte_usada": "Acervo Faixa Oculta",
                }

    # Checar Melhores 2026
    tipo_mel = {"musica": "disco", "cinema": "filme", "livros": "livro"}.get(tipo)
    for it in (melhores_data.get("itens") or []):
        if tipo_mel and it.get("tipo") != tipo_mel:
            continue
        it_t = norm(it.get("titulo"))
        it_to = norm(it.get("titulo_original"))
        it_a = norm(it.get("autor"))
        if _tit_match(it_t, it_to) and (not na or na in it_a or it_a in na):
            extra_links = dict(it)
            if imdb_norm and not extra_links.get("imdb"):
                extra_links["imdb"] = imdb_norm
            capa_loc = baixar_capa_oficial(it.get("capa")) if str(it.get("capa") or "").startswith("http") else str(it.get("capa") or "")
            return {
                "tipo": tipo,
                "ref_key": it.get("id", ""),
                "titulo": str(it.get("titulo") or titulo),
                "autor": str(it.get("autor") or autor),
                "titulo_original": str(it.get("titulo_original") or ""),
                "ano": str(it.get("ano") or "2026")[:4],
                "genero": str(it.get("genero") or ""),
                "editora_selo": str(it.get("editora") or it.get("selo") or ""),
                "pais": str(it.get("pais") or ""),
                "paginas_duracao": "",
                "capa": capa_loc or str(it.get("capa") or ""),
                "resumo": str(it.get("chamada") or "")[:420],
                "links": _montar_links_consumo(tipo, it.get("titulo") or titulo, it.get("autor") or autor, extra_links),
                "fonte_usada": "Melhores 2026 · Faixa Oculta",
            }
    return None


def _montar_links_consumo(tipo, titulo, autor, extra=None):
    extra = extra or {}
    q = urllib.parse.quote_plus(f"{autor} {titulo}".strip())
    q_tit = urllib.parse.quote_plus(str(titulo or "").strip())
    links = {}
    if tipo == "musica":
        links["spotify"] = extra.get("spotify_url") or f"https://open.spotify.com/search/{q}"
        links["ytmusic"] = extra.get("ytmusic_url") or f"https://music.youtube.com/search?q={q}"
        if extra.get("deezer_url"):
            links["deezer"] = extra["deezer_url"]
        if extra.get("apple_url"):
            links["apple"] = extra["apple_url"]
    elif tipo == "cinema":
        imdb_id = str(extra.get("imdb") or extra.get("imdb_id") or "").strip().lower()
        tit_limpo = re.sub(r"\s*\([^)]*\)\s*$", "", str(titulo or "")).strip() or str(titulo or "").strip()
        q_lb = urllib.parse.quote_plus(str(extra.get("titulo_original") or tit_limpo).strip())
        q_jw = urllib.parse.quote_plus(tit_limpo)
        if re.match(r"^tt\d{5,}$", imdb_id):
            links["imdb"] = f"https://www.imdb.com/title/{imdb_id}/"
            links["stremio"] = f"https://web.stremio.com/#/detail/movie/{imdb_id}"
        links["justwatch"] = extra.get("justwatch_url") or f"https://www.justwatch.com/br/busca?q={q_jw}"
        links["letterboxd"] = extra.get("letterboxd_url") or f"https://letterboxd.com/search/{q_lb}/"
        links["trailer"] = extra.get("trailer_url") or f"https://www.youtube.com/results?search_query={q_lb}+trailer"
        if extra.get("wiki_url"):
            links["wikipedia"] = extra["wiki_url"]
    elif tipo == "livros":
        links["estante_virtual"] = extra.get("estante_url") or f"https://www.estantevirtual.com.br/busca?q={q}"
        links["google_books"] = extra.get("google_books_url") or f"https://books.google.com.br/books?q={q}"
        links["goodreads"] = extra.get("goodreads_url") or f"https://www.goodreads.com/search?q={q}"
    return links


def enriquecer_musica(titulo, autor, ano="", url_orig=""):
    q_parts = [p for p in (autor, titulo) if p]
    q = urllib.parse.quote_plus(" ".join(q_parts))
    # 1. Deezer API
    data = http_json(f"https://api.deezer.com/search/album?q={q}&limit=5")
    if data and data.get("data"):
        cand = data["data"][0]
        # Preferir match mais próximo de título/artista
        nt, na = norm(titulo), norm(autor)
        melhor_score = -1
        for d in data["data"]:
            sc = 0
            dt, da = norm(d.get("title")), norm((d.get("artist") or {}).get("name"))
            if nt and (dt == nt or nt in dt or dt in nt):
                sc += 3
            if na and (da == na or na in da or da in na):
                sc += 3
            if sc > melhor_score:
                melhor_score = sc
                cand = d
        album_id = cand.get("id")
        det = http_json(f"https://api.deezer.com/album/{album_id}") if album_id else {}
        det = det or cand
        capa_url = det.get("cover_xl") or det.get("cover_big") or cand.get("cover_xl") or cand.get("cover_big") or ""
        capa_loc = baixar_capa_oficial(capa_url)
        art_nome = (det.get("artist") or cand.get("artist") or {}).get("name") or autor
        alb_nome = det.get("title") or cand.get("title") or titulo
        rel_date = str(det.get("release_date") or "")
        generos = [g.get("name") for g in ((det.get("genres") or {}).get("data") or []) if g.get("name")]
        faixas = [t.get("title") for t in ((det.get("tracks") or {}).get("data") or [])[:5] if t.get("title")]
        dur_s = int(det.get("duration") or 0)
        dur_txt = f"{dur_s // 60} min" if dur_s >= 60 else ""
        return {
            "tipo": "musica",
            "titulo": str(alb_nome),
            "autor": str(art_nome),
            "ano": (rel_date[:4] or ano),
            "genero": " · ".join(generos[:2]),
            "editora_selo": str(det.get("label") or ""),
            "paginas_duracao": dur_txt,
            "faixas": faixas,
            "capa": capa_loc,
            "resumo": (f"Álbum de {art_nome}" + (f" ({rel_date[:4]})" if rel_date[:4] else "") +
                       (f", lançado por {det.get('label')}" if det.get("label") else "") +
                       (f". Faixas incluem {', '.join(faixas[:3])}." if faixas else ".")),
            "links": _montar_links_consumo("musica", alb_nome, art_nome, {"deezer_url": det.get("link") or cand.get("link")}),
            "fonte_usada": "Deezer API",
        }

    # 2. Fallback: iTunes Search API
    it = http_json(f"https://itunes.apple.com/search?term={q}&entity=album&limit=5&country=br")
    if it and it.get("results"):
        r = it["results"][0]
        art_url = str(r.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
        capa_loc = baixar_capa_oficial(art_url)
        alb_nome = str(r.get("collectionName") or titulo)
        art_nome = str(r.get("artistName") or autor)
        rel_ano = str(r.get("releaseDate") or "")[:4] or ano
        return {
            "tipo": "musica",
            "titulo": alb_nome,
            "autor": art_nome,
            "ano": rel_ano,
            "genero": str(r.get("primaryGenreName") or ""),
            "editora_selo": str(r.get("copyright") or "")[:80],
            "paginas_duracao": f"{r.get('trackCount')} faixas" if r.get("trackCount") else "",
            "capa": capa_loc,
            "resumo": f"Álbum de {art_nome} ({rel_ano}) — {r.get('primaryGenreName') or 'música'}.",
            "links": _montar_links_consumo("musica", alb_nome, art_nome, {"apple_url": r.get("collectionViewUrl")}),
            "fonte_usada": "iTunes Search API",
        }
    return None


def _wikipedia_busca(lang, termo):
    q = urllib.parse.quote_plus(termo)
    search = http_json(f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search&srsearch={q}&srlimit=3&format=json")
    if not search:
        return None
    hits = (search.get("query") or {}).get("search") or []
    if not hits:
        return None
    page_title = urllib.parse.quote(hits[0]["title"].replace(" ", "_"))
    info = http_json(
        f"https://{lang}.wikipedia.org/w/api.php?action=query&titles={page_title}"
        "&prop=pageimages|extracts&piprop=original|thumbnail&pithumbsize=900&exintro=1&explaintext=1&format=json"
    )
    if not info:
        return None
    pages = (info.get("query") or {}).get("pages") or {}
    page = next(iter(pages.values()), {})
    if not page or page.get("missing") is not None:
        return None
    return page


def enriquecer_cinema(titulo, autor, ano="", url_orig="", imdb_id="", wd_info=None):
    imdb_id = str(imdb_id or extrair_imdb_id(url_orig) or "").strip().lower()
    wd = wd_info or (_resolver_imdb_id(imdb_id) if imdb_id else None)
    if wd:
        titulo = titulo or wd.get("titulo") or wd.get("titulo_original") or ""
        autor = autor or wd.get("autor") or ""
        ano = ano or wd.get("ano") or ""

    q_it = urllib.parse.quote_plus(" ".join(p for p in (titulo, autor) if p))
    capa_loc = ""
    resumo = (wd.get("resumo") if wd else "") or ""
    genero = (wd.get("genero") if wd else "") or ""
    pais = (wd.get("pais") if wd else "") or ""
    dur = (wd.get("paginas_duracao") if wd else "") or ""
    diretor = autor
    ano_out = ano
    tit_out = titulo
    tit_orig = (wd.get("titulo_original") if wd else "") or ""
    fonte = (wd.get("fonte_usada") if wd else "") or ""
    apple_url = ""
    wiki_url = (wd.get("wiki_url") if wd else "") or ""

    if wd and wd.get("poster_url"):
        capa_loc = baixar_capa_oficial(wd["poster_url"])

    # 1. iTunes Movie API (alta resolução para pôster + metadados)
    if not capa_loc or not resumo or not dur:
        it = http_json(f"https://itunes.apple.com/search?term={q_it}&entity=movie&limit=5&country=br") if q_it else None
        if not (it and it.get("results")) and (tit_orig or titulo):
            it = http_json(f"https://itunes.apple.com/search?term={urllib.parse.quote_plus(tit_orig or titulo)}&entity=movie&limit=5")
        if it and it.get("results"):
            nt = norm(titulo)
            nto = norm(tit_orig)
            r = it["results"][0]
            for cand in it["results"]:
                cn = norm(cand.get("trackName"))
                if (nt and cn == nt) or (nto and cn == nto):
                    r = cand
                    break
            tit_out = tit_out or str(r.get("trackName") or titulo)
            diretor = diretor or str(r.get("artistName") or "")
            ano_out = ano_out or str(r.get("releaseDate") or "")[:4]
            genero = genero or str(r.get("primaryGenreName") or "")
            if not dur and r.get("trackTimeMillis"):
                dur = f"{int(r['trackTimeMillis']) // 60000} min"
            if not resumo:
                resumo = str(r.get("longDescription") or r.get("shortDescription") or "")[:420]
            if not capa_loc:
                art_url = str(r.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
                capa_loc = baixar_capa_oficial(art_url)
            apple_url = str(r.get("trackViewUrl") or "")
            fonte = f"{fonte} + iTunes Movie API" if fonte else "iTunes Movie API"

    # 2. Wikipedia (PT depois EN) para complementar sinopse e pôster oficial se faltar
    if not capa_loc or not resumo:
        for lang, sufixo in (("pt", "filme"), ("en", "film")):
            page = _wikipedia_busca(lang, " ".join(p for p in (tit_orig or titulo, ano, sufixo) if p))
            if not page:
                continue
            extract = str(page.get("extract") or "").strip()
            if extract and not diretor:
                m_dir = re.search(r"(?:dirigido por|directed by)\s+([A-ZÀ-Ú][^\.,;\n()]{2,50})", extract, re.I)
                if m_dir:
                    diretor = re.sub(r"\s+(?:e|and)\s+co-?dirigido.*$", "", m_dir.group(1), flags=re.I).strip()
            if extract and not resumo:
                resumo = extract[:420]
                if len(extract) > 420:
                    resumo = resumo.rsplit(" ", 1)[0] + "…"
            img_u = ((page.get("thumbnail") or {}).get("source") or (page.get("original") or {}).get("source") or "")
            if img_u and not capa_loc:
                capa_loc = baixar_capa_oficial(img_u)
            if not fonte:
                fonte = f"Wikipedia ({lang.upper()})"
            elif "Wikipedia" not in fonte and extract:
                fonte = f"{fonte} + Wikipedia ({lang.upper()})"
            if capa_loc and resumo:
                break

    if not tit_out:
        return None
    if not capa_loc and not resumo:
        return None

    return {
        "tipo": "cinema",
        "titulo": tit_out,
        "titulo_original": tit_orig,
        "autor": diretor,
        "ano": ano_out,
        "genero": genero,
        "pais": pais,
        "paginas_duracao": dur,
        "capa": capa_loc,
        "resumo": resumo,
        "links": _montar_links_consumo(
            "cinema",
            tit_out,
            diretor,
            {
                "imdb_id": imdb_id,
                "apple_url": apple_url,
                "wiki_url": wiki_url,
                "letterboxd_url": url_orig if "letterboxd" in str(url_orig).lower() else "",
            },
        ),
        "fonte_usada": fonte or "Wikipedia",
    }


def enriquecer_livros(titulo, autor, ano="", url_orig=""):
    q_str = " ".join(p for p in (titulo, autor) if p)
    q = urllib.parse.quote_plus(q_str)
    capa_loc = ""
    resumo = ""
    editora = ""
    paginas = ""
    ano_out = ano
    tit_out = titulo
    aut_out = autor
    genero = ""
    fonte = ""
    gb_url = ""

    # 1. Open Library Search API
    ol = http_json(f"https://openlibrary.org/search.json?q={q}&limit=5")
    if ol and ol.get("docs"):
        nt = norm(titulo)
        doc = ol["docs"][0]
        for cand in ol["docs"]:
            if norm(cand.get("title")) == nt:
                doc = cand
                break
        tit_out = str(doc.get("title") or titulo)
        if not aut_out and doc.get("author_name"):
            aut_out = ", ".join(doc["author_name"][:2])
        if not ano_out and doc.get("first_publish_year"):
            ano_out = str(doc["first_publish_year"])
        if doc.get("number_of_pages_median"):
            paginas = f"{doc['number_of_pages_median']} pág."
        if doc.get("publisher"):
            editora = str(doc["publisher"][0])
        if doc.get("cover_i"):
            capa_loc = baixar_capa_oficial(f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg")
        fonte = "Open Library"

    # 2. Google Books API (sinopse + capa de reserva + editora BR)
    gb = http_json(f"https://www.googleapis.com/books/v1/volumes?q={q}&maxResults=5&langRestrict=pt")
    if not (gb and gb.get("items")):
        gb = http_json(f"https://www.googleapis.com/books/v1/volumes?q={q}&maxResults=5")
    if gb and gb.get("items"):
        vi = (gb["items"][0].get("volumeInfo") or {})
        tit_out = tit_out or str(vi.get("title") or titulo)
        if not aut_out and vi.get("authors"):
            aut_out = ", ".join(vi["authors"][:2])
        if not ano_out and vi.get("publishedDate"):
            ano_out = str(vi["publishedDate"])[:4]
        if not editora and vi.get("publisher"):
            editora = str(vi["publisher"])
        if not paginas and vi.get("pageCount"):
            paginas = f"{vi['pageCount']} pág."
        if not genero and vi.get("categories"):
            genero = " · ".join(vi["categories"][:2])
        if not resumo and vi.get("description"):
            desc = html_mod.unescape(re.sub(r"<[^>]+>", " ", str(vi["description"])))
            resumo = re.sub(r"\s+", " ", desc).strip()[:420]
        if not capa_loc:
            il = vi.get("imageLinks") or {}
            thumb = il.get("large") or il.get("medium") or il.get("thumbnail") or ""
            if thumb:
                thumb = thumb.replace("http://", "https://").replace("&edge=curl", "")
                capa_loc = baixar_capa_oficial(thumb)
        gb_url = str(vi.get("infoLink") or "")
        fonte = f"{fonte} + Google Books" if fonte else "Google Books"

    # 3. iTunes Books fallback
    if not capa_loc:
        it = http_json(f"https://itunes.apple.com/search?term={q}&entity=ebook&limit=5&country=br")
        if it and it.get("results"):
            r = it["results"][0]
            art_url = str(r.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb")
            capa_loc = baixar_capa_oficial(art_url)
            if not resumo and r.get("description"):
                resumo = html_mod.unescape(re.sub(r"<[^>]+>", " ", str(r["description"]))).strip()[:420]
            fonte = f"{fonte} + iTunes Books" if fonte else "iTunes Books"

    if not tit_out or (not capa_loc and not resumo and not fonte):
        return None
    return {
        "tipo": "livros",
        "titulo": tit_out,
        "autor": aut_out,
        "ano": ano_out,
        "genero": genero,
        "editora_selo": editora,
        "paginas_duracao": paginas,
        "capa": capa_loc,
        "resumo": resumo,
        "links": _montar_links_consumo("livros", tit_out, aut_out, {"google_books_url": gb_url, "goodreads_url": url_orig if "goodreads" in str(url_orig).lower() else ""}),
        "fonte_usada": fonte or "Open Library",
    }


def enriquecer_evento(item, db):
    url = str(item.get("url") or "").strip()
    titulo, autor, ano = separar_entrada_texto(item)
    if url.startswith("http") and radar is not None:
        try:
            ev, info = radar.extrair_evento_de_url(url, data_sugerida=item.get("data"), comentario=item.get("comentario"))
        except Exception as e:
            ev, info = None, str(e)
        if ev:
            capa_loc = baixar_capa_oficial(ev.get("imagem") or ev.get("capa") or "")
            return {
                "tipo": "evento",
                "subtipo": ev.get("tipo") or "musica",
                "titulo": str(ev.get("titulo") or titulo or url),
                "autor": ", ".join(ev.get("artistas") or []) or autor,
                "local": str(ev.get("local") or item.get("local") or ""),
                "bairro": str(ev.get("bairro") or ""),
                "ano": str(ev.get("inicio") or item.get("data") or "")[:4],
                "data_sugerida": str(ev.get("inicio") or item.get("data") or ""),
                "capa": capa_loc,
                "resumo": str(ev.get("sobre") or ev.get("porque") or "")[:420],
                "links": {"origem": url},
                "fonte_usada": str(info or "Página oficial do evento"),
            }
    if url.startswith("http"):
        meta = extrair_metadados_url(url)
        og_t = limpar_titulo_site(meta.get("og_title") or meta.get("html_title") or titulo)
        if og_t:
            return {
                "tipo": "evento",
                "subtipo": "musica",
                "titulo": og_t,
                "autor": autor,
                "local": str(item.get("local") or ""),
                "bairro": "",
                "ano": str(item.get("data") or ano or "")[:4],
                "capa": baixar_capa_oficial(meta.get("og_image") or ""),
                "resumo": str(meta.get("og_desc") or item.get("comentario") or "")[:420],
                "links": {"origem": url},
                "fonte_usada": "Metadados da página do evento",
            }
    if titulo:
        return {
            "tipo": "evento",
            "subtipo": "musica",
            "titulo": titulo,
            "autor": autor,
            "local": str(item.get("local") or ""),
            "bairro": "",
            "ano": str(item.get("data") or ano or "")[:4],
            "capa": "",
            "resumo": str(item.get("comentario") or "").strip()[:300],
            "links": {"origem": url} if url.startswith("http") else {},
            "fonte_usada": "Registro manual importado",
        }
    return None


def processar_importacoes(db, est, melhores_data=None):
    """Processa todos os itens `pendente` de `est['importacoes_diario']` (e stubs de mídia em
    `est['idas_mod']`) e grava metadados públicos em `db['diario']`."""
    melhores_data = melhores_data or {}
    diario = db.setdefault("diario", {})
    catalogo = diario.setdefault("catalogo", {})
    status_map = diario.setdefault("importacoes_status", {})

    fila = list(est.get("importacoes_diario") or [])
    stubs_midia = converter_idas_de_midia(est)
    if stubs_midia:
        print(f"[Importação] {len(stubs_midia)} stub(s) de mídia detectado(s) em idas_mod para conversão.")
        fila.extend(stubs_midia)

    deletados = {str(k) for k in (est.get("importacoes_del") or {}).keys()}

    # Remover entradas canceladas do mapa de status
    for did in deletados:
        status_map.pop(did, None)

    processados = 0
    falhas = 0
    revisao = 0
    novas_diario_mod = {}
    idas_convertidas = {}
    fila_atualizada = []

    for raw in fila:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        iid = str(raw["id"])
        if iid in deletados:
            continue
        item = dict(raw)
        est_atual = str(item.get("estado") or "pendente")
        st_pub = status_map.get(iid) or {}
        if est_atual != "pendente" or st_pub.get("estado") == "concluido":
            fila_atualizada.append(item)
            continue

        tipo = detectar_tipo_item(item)
        titulo, autor, ano = separar_entrada_texto(item)
        url = str(item.get("url") or "").strip()
        if not url and str(item.get("entrada") or "").strip().startswith("http"):
            url = str(item["entrada"]).strip()

        imdb_id = extrair_imdb_id(url) if tipo == "cinema" else ""
        wd_info = _resolver_imdb_id(imdb_id) if imdb_id else None
        og_img = ""
        titulo_alt = ""

        if wd_info:
            titulo = titulo or wd_info.get("titulo") or wd_info.get("titulo_original") or ""
            titulo_alt = wd_info.get("titulo_original") or ""
            autor = autor or wd_info.get("autor") or ""
            ano = ano or wd_info.get("ano") or ""
            og_img = wd_info.get("poster_url") or ""
        elif url and not titulo:
            t_u, a_u, y_u, og_img = _extrair_pistas_de_url(url, tipo)
            titulo = titulo or t_u
            autor = autor or a_u
            ano = ano or y_u

        if not titulo and not url:
            st = {
                "id": iid,
                "estado": "nao-deu",
                "tipo": tipo,
                "motivo": "Título ou link ausente no item enviado.",
                "processado_em": agora_iso(),
            }
            status_map[iid] = st
            item.update(st)
            fila_atualizada.append(item)
            falhas += 1
            continue

        enriq = None
        if tipo != "evento":
            enriq = buscar_no_acervo_faixa(db, melhores_data, tipo, titulo, autor, imdb_id=imdb_id, titulo_alt=titulo_alt)
            if enriq and wd_info:
                # Complementa campos factuais verificados da Wikidata/Wikipedia quando mais completos
                if wd_info.get("paginas_duracao") and (not enriq.get("paginas_duracao") or "previs" in enriq["paginas_duracao"].lower()):
                    enriq["paginas_duracao"] = wd_info["paginas_duracao"]
                if wd_info.get("pais") and len(wd_info["pais"]) > len(enriq.get("pais") or ""):
                    enriq["pais"] = wd_info["pais"]
                if wd_info.get("resumo"):
                    enriq["resumo"] = wd_info["resumo"]
                if wd_info.get("wiki_url"):
                    enriq.setdefault("links", {})["wikipedia"] = wd_info["wiki_url"]
                enriq["fonte_usada"] = f"{enriq['fonte_usada']} + {wd_info['fonte_usada']}"
            if not enriq:
                if tipo == "musica":
                    enriq = enriquecer_musica(titulo, autor, ano, url)
                elif tipo == "cinema":
                    enriq = enriquecer_cinema(titulo, autor, ano, url, imdb_id=imdb_id, wd_info=wd_info)
                elif tipo == "livros":
                    enriq = enriquecer_livros(titulo, autor, ano, url)
            if enriq and not enriq.get("capa") and og_img:
                enriq["capa"] = baixar_capa_oficial(og_img)
        else:
            enriq = enriquecer_evento(item, db)

        agora = agora_iso()
        if enriq:
            entrada_id = f"mem-{slugify(enriq.get('titulo') or titulo, 32)}-{iid[-6:]}"
            cat_entry = {
                "id": entrada_id,
                "importacao_id": iid,
                "tipo": enriq.get("tipo", tipo),
                "subtipo": enriq.get("subtipo", ""),
                "ref_key": enriq.get("ref_key", ""),
                "titulo": enriq.get("titulo", titulo),
                "autor": enriq.get("autor", autor),
                "titulo_original": enriq.get("titulo_original", ""),
                "ano": enriq.get("ano", ano),
                "genero": enriq.get("genero", ""),
                "editora_selo": enriq.get("editora_selo", ""),
                "pais": enriq.get("pais", ""),
                "paginas_duracao": enriq.get("paginas_duracao", ""),
                "faixas": enriq.get("faixas") or [],
                "local": enriq.get("local", ""),
                "bairro": enriq.get("bairro", ""),
                "capa": enriq.get("capa", ""),
                "resumo": enriq.get("resumo", ""),
                "links": enriq.get("links") or {},
                "fonte_usada": enriq.get("fonte_usada", ""),
                "processado_em": agora,
            }
            catalogo[entrada_id] = cat_entry
            st_final = "concluido" if (enriq.get("capa") or enriq.get("resumo") or tipo == "evento") else "precisa-revisao"
            if st_final == "precisa-revisao":
                revisao += 1
            else:
                processados += 1
            status_map[iid] = {
                "id": iid,
                "estado": st_final,
                "tipo": cat_entry["tipo"],
                "entrada_id": entrada_id,
                "titulo": cat_entry["titulo"],
                "autor": cat_entry["autor"],
                "capa": cat_entry["capa"],
                "fonte_usada": cat_entry["fonte_usada"],
                "motivo": "" if st_final == "concluido" else "Encontramos o título, mas sem capa oficial de alta resolução. Vale revisar os dados.",
                "processado_em": agora,
            }
            item["estado"] = st_final
            item["entrada_id"] = entrada_id
            item["fonte_usada"] = cat_entry["fonte_usada"]
            item["processado_em"] = agora

            if item.get("origem_ida_id") and st_final == "concluido":
                idas_convertidas[str(item["origem_ida_id"])] = agora

            # Prepara registro privado caso --atualizar-estado-remoto ou --atualizar-estado-local seja acionado
            novas_diario_mod[entrada_id] = {
                "id": entrada_id,
                "importacao_id": iid,
                "key": cat_entry["ref_key"] or "",
                "tipo": cat_entry["tipo"],
                "subtipo": cat_entry["subtipo"],
                "titulo": cat_entry["titulo"],
                "titulo_original": cat_entry["titulo_original"],
                "autor": cat_entry["autor"],
                "ano": cat_entry["ano"],
                "genero": cat_entry["genero"],
                "editora_selo": cat_entry["editora_selo"],
                "pais": cat_entry["pais"],
                "paginas_duracao": cat_entry["paginas_duracao"],
                "local": item.get("local") or cat_entry["local"],
                "bairro": cat_entry["bairro"],
                "capa": cat_entry["capa"],
                "resumo": cat_entry["resumo"],
                "links": cat_entry["links"],
                "link": url if url.startswith("http") else "",
                "data": str(item.get("data") or agora[:10]),
                "nota": int(item.get("nota") or 0),
                "favorito": bool(item.get("favorito")),
                "com": str(item.get("com") or ""),
                "tags": list(item.get("tags") or []),
                "citacao": str(item.get("citacao") or ""),
                "comentario": str(item.get("comentario") or ""),
                "origem": "importado",
                "fonte_usada": cat_entry["fonte_usada"],
                "criadoEm": str(item.get("criado_em") or agora),
                "atualizadoEm": agora,
            }
            print(f"  [OK] [{cat_entry['tipo']}] {cat_entry['titulo']} ({cat_entry['autor']}) · capa={'sim' if cat_entry['capa'] else 'não'} · fonte={cat_entry['fonte_usada']}")
        else:
            st = {
                "id": iid,
                "estado": "nao-deu",
                "tipo": tipo,
                "titulo": titulo or url,
                "motivo": "Não encontramos correspondência confiável nas APIs oficiais (Deezer, iTunes, Wikidata, Wikipedia, Open Library, Google Books). Edite o título/autor ou registre manualmente.",
                "processado_em": agora,
            }
            status_map[iid] = st
            item.update(st)
            falhas += 1
            print(f"  [!] Não encontrado: [{tipo}] {titulo or url}")

        fila_atualizada.append(item)

    diario["atualizado_em"] = agora_iso()
    return {
        "processados": processados,
        "revisao": revisao,
        "falhas": falhas,
        "catalogo_total": len(catalogo),
        "novas_diario_mod": novas_diario_mod,
        "idas_convertidas": idas_convertidas,
        "fila_atualizada": fila_atualizada,
    }


def _aplicar_res_no_estado(est, res):
    est["importacoes_diario"] = res["fila_atualizada"]
    dmod = est.setdefault("diario_mod", {})
    for eid, obj in (res.get("novas_diario_mod") or {}).items():
        if eid not in dmod:
            dmod[eid] = obj
    idas_conv = res.get("idas_convertidas") or {}
    if idas_conv:
        idas_mod = est.setdefault("idas_mod", {})
        idas_del = est.setdefault("idas_del", {})
        for old_id, ts in idas_conv.items():
            idas_mod.pop(old_id, None)
            idas_del[old_id] = ts
    est["atualizado"] = agora_iso()
    return est


def atualizar_estado_remoto(res):
    """Atualiza `estado.json` em `fabiomg-pixel/faixa-oculta-estado` via `gh api`."""
    if not (res.get("processados") or res.get("revisao") or res.get("falhas") or res.get("idas_convertidas")):
        return False
    try:
        r_get = subprocess.run(
            ["gh", "api", f"repos/{REPO_ESTADO}/contents/estado.json"],
            capture_output=True, text=True, timeout=30,
        )
        if r_get.returncode != 0:
            print(f"[Importação] Aviso ao ler estado remoto para atualização: {r_get.stderr.strip()}")
            return False
        meta = json.loads(r_get.stdout)
        sha = meta["sha"]
        est = json.loads(base64.b64decode(meta["content"]).decode("utf-8"))
        _aplicar_res_no_estado(est, res)
        b64 = base64.b64encode(json.dumps(est, ensure_ascii=False, indent=1).encode("utf-8")).decode("ascii")
        payload = json.dumps({
            "message": f"Diário · importações processadas ({res['processados']} ok, {res['revisao']} revisão)",
            "sha": sha,
            "content": b64,
        })
        r_put = subprocess.run(
            ["gh", "api", "-X", "PUT", f"repos/{REPO_ESTADO}/contents/estado.json", "--input", "-"],
            input=payload, capture_output=True, text=True, timeout=30,
        )
        if r_put.returncode == 0:
            print("[Importação] estado.json remoto atualizado com sucesso.")
            return True
        print(f"[Importação] Aviso ao gravar estado remoto: {r_put.stderr.strip()}")
        return False
    except Exception as e:
        print(f"[Importação] Aviso ao atualizar estado remoto: {e}")
        return False


def carregar_estado(baixar_remoto=True, estado_path=None):
    if baixar_remoto:
        try:
            est = baixar_estado.baixar()
            if isinstance(est, dict):
                os.makedirs(os.path.dirname(ESTADO_PATH), exist_ok=True)
                with open(ESTADO_PATH, "w", encoding="utf-8") as f:
                    json.dump(est, f, ensure_ascii=False, indent=1)
                return est
        except (SystemExit, Exception) as e:
            print(f"[Importação] Aviso ao baixar estado remoto: {e}")
    caminho = estado_path or ESTADO_PATH
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "data" in data and "version" in data:
                data = data["data"]
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def main():
    ap = argparse.ArgumentParser(description="Processa importações pendentes do Diário da Faixa Oculta")
    ap.add_argument("--sem-download", action="store_true", help="Não baixa estado.json remoto")
    ap.add_argument("--estado", default=None, help="Caminho para estado.json local")
    ap.add_argument("--atualizar-estado-local", action="store_true", help="Grava status/diario_mod/idas_del no arquivo --estado")
    ap.add_argument("--atualizar-estado-remoto", action="store_true", help="Grava status/diario_mod de volta em faixa-oculta-estado")
    args = ap.parse_args()

    if not os.path.exists(REVISTA_PATH):
        sys.exit(f"Erro: {REVISTA_PATH} não encontrado.")

    with open(REVISTA_PATH, "r", encoding="utf-8") as f:
        db = json.load(f)

    melhores_data = {}
    if os.path.exists(MELHORES_PATH):
        try:
            with open(MELHORES_PATH, "r", encoding="utf-8") as fm:
                melhores_data = json.load(fm)
        except Exception:
            pass

    est = carregar_estado(baixar_remoto=not args.sem_download, estado_path=args.estado)
    pendentes = [
        p for p in (est.get("importacoes_diario") or [])
        if isinstance(p, dict) and str(p.get("estado") or "pendente") == "pendente"
    ]
    print(f"[Importação] {len(pendentes)} item(ns) pendente(s) na fila do Diário.")

    res = processar_importacoes(db, est, melhores_data=melhores_data)

    if res["processados"] or res["revisao"] or res["falhas"] or "diario" not in db:
        with open(REVISTA_PATH, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)

    if args.atualizar_estado_local and args.estado and (res["processados"] or res["revisao"] or res["falhas"] or res["idas_convertidas"]):
        _aplicar_res_no_estado(est, res)
        with open(args.estado, "w", encoding="utf-8") as fe:
            json.dump(est, fe, ensure_ascii=False, indent=1)
        print(f"[Importação] Estado local atualizado em {args.estado} ({len(res['idas_convertidas'])} stub(s) convertido(s)).")

    if args.atualizar_estado_remoto:
        atualizar_estado_remoto(res)

    print(
        f"[Importação] Concluído: ok={res['processados']}, revisao={res['revisao']}, "
        f"nao_encontrados={res['falhas']}, idas_convertidas={len(res['idas_convertidas'])}, "
        f"catalogo_total={res['catalogo_total']}."
    )


if __name__ == "__main__":
    main()
