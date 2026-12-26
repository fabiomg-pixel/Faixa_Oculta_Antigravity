#!/usr/bin/env python3
"""
Extrator real de texto aberto das fontes do boletim diário da Faixa Oculta.

Para cada fonte com URL HTTP real na edição alvo:
- Tenta baixar a página usando User-Agent transparente (sem burlar paywall/403/CAPTCHA).
- Extrai parágrafos editoriais reais de <article>/<main>/<p> (filtrando menus, cookies e rodapés).
- Se conseguir >= 3 parágrafos substanciais (>= 600 chars), grava em `texto_integral`
  com `origem_texto: "extraido_web"`.
- Caso contrário (paywall, 403, timeout, vídeo ou página JS vazia), preserva a síntese
  existente e marca honestamente `origem_texto: "sintese"` (ou `"rss"`).

Uso:
  python3 tools/extrair_textos_fontes.py --dia 2026-12-26
"""

import argparse
import concurrent.futures
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from bs4 import BeautifulSoup
try:
    import certifi
except ImportError:
    certifi = None

UA = "FaixaOcultaBot/1.0 (contact@faixaoculta.com; +https://github.com/fabiomg-pixel/Faixa_Oculta_Antigravity)"

RUIDO_SUBSTRINGS = (
    "aceitar cookies", "accept cookies", "política de privacidade", "privacy policy",
    "termos de uso", "terms of use", "assine agora", "subscribe now", "sign up for",
    "cadastre-se na newsletter", "inscreva-se na newsletter", "siga-nos no", "follow us on",
    "todos os direitos reservados", "all rights reserved", "copyright", "compartilhar no whatsapp",
    "leia também:", "veja também:", "read more:", "receba notícias", "continue lendo",
    "ja sou assinante", "já sou assinante", "faça login", "criar conta gratuita",
    "use este código", "publicidade", "conteúdo exclusivo para assinantes",
    "para continuar lendo", "ativar notificações", "baixar o app", "baixe o aplicativo",
    "our journalism", "support the guardian", "become a supporter", "manage your cookies",
    "skip to main content", "advertisement", "share this article", "copy link",
)

PAYWALL_MARKERS = (
    "exclusivo para assinantes", "para continuar lendo, assine", "subscribe to continue reading",
    "this article is for subscribers", "contenu réservé aux abonnés", "solo para suscriptores",
)


def _ssl_ctx():
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


def _normalizar_url(url: str) -> str:
    u = (url or "").strip()
    if "*https://" in u:
        u = "https://" + u.split("*https://", 1)[1]
    elif "*http://" in u:
        u = "http://" + u.split("*http://", 1)[1]
    p = urllib.parse.urlsplit(u)
    path = urllib.parse.quote(urllib.parse.unquote(p.path), safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(urllib.parse.unquote(p.query), safe="=&/:@!$'()*+,;-._~")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, query, ""))


def _limpar_espacos(txt: str) -> str:
    txt = unescape(txt or "")
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _eh_paragrafo_valido(p: str) -> bool:
    if len(p) < 55:
        return False
    if re.search(r"https?://\S+", p):
        return False
    pl = p.lower()
    if any(r in pl for r in RUIDO_SUBSTRINGS):
        return False
    # Evitar blocos só de maiúsculas ou navegação curta
    if len(p) < 90 and p.isupper():
        return False
    return True


def extrair_paragrafos_url(url: str, timeout: int = 12):
    if not url or not url.startswith(("http://", "https://")):
        return None, "sem_url"
    url = _normalizar_url(url)
    if "/video/" in url.lower() or "/flux-video-immersif/" in url.lower():
        return None, "video"

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                return None, f"http_{status}"
            raw = resp.read(1_500_000)
            ct = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ct and "xml" not in ct and ct:
                return None, "nao_html"
            charset = "utf-8"
            m = re.search(r"charset=([\w\-]+)", ct)
            if m:
                charset = m.group(1)
            try:
                html = raw.decode(charset, errors="replace")
            except LookupError:
                html = raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return None, f"http_{e.code}"
    except Exception as e:
        return None, f"erro_{type(e).__name__}"

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("script, style, nav, header, footer, aside, form, noscript, figure, figcaption, button, iframe, svg"):
        tag.decompose()

    # Tenta focar no container principal de artigo
    container = (
        soup.select_one("article")
        or soup.select_one('[itemprop="articleBody"]')
        or soup.select_one("main")
        or soup.body
        or soup
    )

    paras = []
    vistos = set()
    for el in container.find_all("p"):
        txt = _limpar_espacos(el.get_text(" ", strip=True))
        if not _eh_paragrafo_valido(txt):
            continue
        chave = txt.lower()[:80]
        if chave in vistos:
            continue
        vistos.add(chave)
        paras.append(txt)
        if len(paras) >= 10:
            break

    total_chars = sum(len(p) for p in paras)
    if len(paras) < 3 or total_chars < 600:
        texto_baixo = _limpar_espacos(container.get_text(" ", strip=True)).lower()
        if any(mk in texto_baixo for mk in PAYWALL_MARKERS):
            return None, "paywall"
        return None, f"curto_{len(paras)}p_{total_chars}c"

    return paras, "ok"


def processar_dia(caminho_json: str, dia_id: str, workers: int = 8):
    with open(caminho_json, "r", encoding="utf-8") as f:
        rev = json.load(f)

    if dia_id not in rev.get("dias", {}):
        print(f"[ERRO] Dia '{dia_id}' não encontrado em {caminho_json}.", file=sys.stderr)
        return 1

    d = rev["dias"][dia_id]
    alvos = []
    for ni, nota in enumerate(d.get("notas", [])):
        # Apenas notas nacionais em PT-BR são extraídas diretamente para texto em PT-BR;
        # para notas internacionais traduzidas, não sobrescrevemos tradução PT-BR com texto em inglês/francês!
        eh_inter = nota.get("escopo") == "internacional"
        for fi, src in enumerate(nota.get("fontes", [])):
            url = (src.get("url") or "").strip()
            ti = src.get("texto_integral") or []
            chars = sum(len(str(p)) for p in ti)
            if eh_inter:
                if src.get("origem_texto") != "extraido_pdf":
                    src["origem_texto"] = "sintese_traduzida"
                continue
            origem_atual = src.get("origem_texto")
            if origem_atual in ("extraido_web", "extraido_pdf") and len(ti) >= 3 and chars >= 600:
                continue
            if url.startswith(("http://", "https://")):
                alvos.append((ni, fi, src.get("fonte") or src.get("veiculo") or "?", url))
            elif not origem_atual:
                src["origem_texto"] = "sintese"

    print(f"[Extrator] Dia {dia_id}: {len(alvos)} fontes nacionais abertas para tentativa de extração...")

    ok_count = 0
    falhas = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(extrair_paragrafos_url, url): (ni, fi, nome, url) for (ni, fi, nome, url) in alvos}
        for fut in concurrent.futures.as_completed(fut_map):
            ni, fi, nome, url = fut_map[fut]
            src = d["notas"][ni]["fontes"][fi]
            paras, status = fut.result()
            if status == "ok" and paras:
                src["texto_integral"] = paras
                src["origem_texto"] = "extraido_web"
                src["acesso"] = "Texto completo extraído da página aberta."
                ok_count += 1
                print(f"  [OK] {nome}: {len(paras)} págs/parágrafos ({sum(len(p) for p in paras)} chars) <- {url[:70]}")
            else:
                src["origem_texto"] = "sintese"
                falhas[status] = falhas.get(status, 0) + 1
                print(f"  [--] {nome}: {status} <- {url[:70]}")

    with open(caminho_json, "w", encoding="utf-8") as f:
        json.dump(rev, f, ensure_ascii=False, indent=2)

    print(f"\n[Extrator] Concluído: {ok_count}/{len(alvos)} fontes extraídas com texto real completo.")
    if falhas:
        print(f"[Extrator] Mantidas como síntese (motivos): {falhas}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="data/revista.json")
    ap.add_argument("--dia", required=True)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    sys.exit(processar_dia(args.json, args.dia, args.workers))


if __name__ == "__main__":
    main()
