#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gera recortes leves de 1 página dos PDFs de jornais/revistas arquivados no Google Drive privado
e grava `pagina_pdf` + `url_pdf` (link direto de 1 clique no Drive) em cada reportagem e colunista.

Na capa/manchete do jornal, `m["url_pdf"]` permanece apontando para o PDF completo (página 1).
Em cada notícia (`reportagens[*]`) e colunista (`colunistas[*]`), `url_pdf` aponta para o recorte
da página exata daquela matéria no Google Drive privado (`Meu Drive/Faixa Oculta PDFs/Recortes/<data>/`).
"""

import glob
import os
import re
import subprocess
import time
import unicodedata

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None


def _encontrar_drive_base():
    env_dir = os.environ.get("FAIXA_PDF_ARCHIVE_DIR")
    if env_dir:
        return os.path.normpath(env_dir)
    cands = sorted(glob.glob(os.path.expanduser("~/Library/CloudStorage/GoogleDrive-*/Meu Drive/Faixa Oculta PDFs")))
    if cands:
        return cands[0]
    return os.path.expanduser("~/Library/CloudStorage/GoogleDrive-fabiomg@biof.ufrj.br/Meu Drive/Faixa Oculta PDFs")


PDF_ARCHIVE_DIR = _encontrar_drive_base()


def _norm(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", _norm(s)).strip("-")[:48] or "doc"


def obter_url_pdf_drive(caminho_drive, aguardar_s=6):
    if not caminho_drive or not os.path.exists(caminho_drive):
        return None
    tentativas = max(1, int(aguardar_s * 2))
    for i in range(tentativas):
        try:
            proc = subprocess.run(
                ["xattr", "-p", "com.google.drivefs.item-id#S", caminho_drive],
                capture_output=True, text=True, timeout=4,
            )
            fid = (proc.stdout or "").strip()
            if fid and re.match(r"^[A-Za-z0-9_\-]{15,}$", fid):
                return f"https://drive.google.com/file/d/{fid}/view"
        except Exception:
            pass
        if i + 1 < tentativas:
            time.sleep(0.5)
    return None


def localizar_pdf_jornal(veiculo, data_iso, perfil="diario"):
    from datetime import datetime, timedelta
    pasta_tipo = "Revistas" if perfil == "semana" else "Jornais"
    nome_safe = re.sub(r'[\\/:*?"<>|]+', "-", str(veiculo)).strip()
    datas = []
    if data_iso and re.match(r"^\d{4}-\d{2}-\d{2}$", str(data_iso)[:10]):
        base_dt = datetime.strptime(str(data_iso)[:10], "%Y-%m-%d").date()
        janela = range(0, -10, -1) if perfil == "semana" else [0, -1, 1, -2]
        for off in janela:
            datas.append((base_dt + timedelta(days=off)).strftime("%Y-%m-%d"))
    for dt_s in datas:
        cand = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, dt_s, f"{nome_safe} - {dt_s}.pdf")
        if os.path.exists(cand):
            return cand, dt_s
    # Fallback parcial pelo nome normalizado na mesma data
    nv = _norm(veiculo)
    for dt_s in datas:
        pasta = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, dt_s)
        if not os.path.isdir(pasta):
            continue
        for fn in os.listdir(pasta):
            if fn.lower().endswith(".pdf") and nv in _norm(fn):
                return os.path.join(pasta, fn), dt_s
    return None, None


def _extrair_numero_pagina(pag_str):
    """Extrai (letra_caderno, numero_int) de strings como 'A19', 'B2', 'p. 14', '1, 14 e 15'."""
    if pag_str is None:
        return None, None
    s = str(pag_str).strip()
    if not s:
        return None, None
    m = re.search(r"\b([A-Za-z])(\d{1,3})\b", s)
    if m:
        return m.group(1).upper(), int(m.group(2))
    nums = [int(x) for x in re.findall(r"\b(\d{1,3})\b", s)]
    if not nums:
        return None, None
    # Se começar com "1, 14", prefere a página interna (14) para matéria completa; se só "1", usa 1
    if len(nums) > 1 and nums[0] == 1 and nums[1] > 1:
        return None, nums[1]
    return None, nums[0]


def _resolver_pagina_fisica(doc, textos_paginas, pag_str, titulo="", autor=""):
    """Mapeia a referência editorial (`pag_str`, ex. 'A19', 'B2', '14') para a página física 1-based do PDF."""
    total = len(doc)
    if total == 0:
        return None
    letra, num = _extrair_numero_pagina(pag_str)

    # Palavras-chave distintivas do título ou autor para confirmar página em PDFs vetoriais
    palavras = [w for w in _norm(f"{titulo} {autor}").split() if len(w) >= 5][:6]

    def _score_pag(p1):
        if not (1 <= p1 <= total) or not palavras:
            return 0
        txt = textos_paginas[p1 - 1]
        if not txt:
            return 0
        return sum(1 for w in palavras if w in txt)

    # 1. Caderno B/C/D/... costuma reiniciar numeração: buscar no texto primeiro
    if letra and letra != "A" and palavras:
        melhor_p, melhor_s = None, 0
        for p1 in range(1, total + 1):
            sc = _score_pag(p1)
            if sc > melhor_s:
                melhor_s, melhor_p = sc, p1
        if melhor_p and melhor_s >= 2:
            return melhor_p

    # 2. Se temos número válido, verificar exato e vizinhos (±2) por afinidade de texto
    if num and 1 <= num <= total:
        if palavras:
            melhor_p, melhor_s = num, _score_pag(num)
            for delta in (-1, 1, -2, 2):
                cand = num + delta
                sc = _score_pag(cand)
                if sc > melhor_s and sc >= 2:
                    melhor_s, melhor_p = sc, cand
            return melhor_p
        return num

    # 3. Sem número explícito: tentar localizar pelo texto do título/autor
    if palavras:
        melhor_p, melhor_s = None, 0
        for p1 in range(2, total + 1):
            sc = _score_pag(p1)
            if sc > melhor_s:
                melhor_s, melhor_p = sc, p1
        if melhor_p and melhor_s >= 3:
            return melhor_p

    return None


def gerar_recortes_para_manchetes(manchetes, data_edicao, perfil="diario", aguardar_sync_s=14):
    """Para cada jornal/revista em `manchetes`, gera recortes de 1 página no Drive para cada reportagem
    e colunista com página identificável, gravando `pagina_pdf` e `url_pdf` individuais.
    Retorna (total_recortes_gerados, total_itens_vinculados).
    """
    if fitz is None:
        return 0, 0

    pendentes = []  # lista de (item_dict, caminho_recorte)
    recortes_criados = 0

    for m in (manchetes or []):
        veiculo = m.get("revista") or m.get("jornal") or ""
        if not veiculo:
            continue
        pdf_path, dt_real = localizar_pdf_jornal(veiculo, data_edicao, perfil=perfil)
        if not pdf_path:
            continue

        # Garantir também url_pdf do jornal completo (página 1)
        if not m.get("url_pdf"):
            u_full = obter_url_pdf_drive(pdf_path, aguardar_s=2)
            if u_full:
                m["url_pdf"] = u_full

        try:
            doc = fitz.open(pdf_path)
        except Exception:
            continue

        total_pags = len(doc)
        textos_paginas = [_norm(doc[i].get_text("text")[:3500]) for i in range(total_pags)]
        dest_dir = os.path.join(PDF_ARCHIVE_DIR, "Recortes", dt_real or str(data_edicao)[:10])
        os.makedirs(dest_dir, exist_ok=True)
        slug_v = _slug(veiculo)

        itens = list(m.get("reportagens") or []) + list(m.get("colunistas") or [])
        for it in itens:
            if not isinstance(it, dict):
                continue
            p_fis = it.get("pagina_pdf")
            if not (isinstance(p_fis, int) and 1 <= p_fis <= total_pags):
                p_fis = _resolver_pagina_fisica(
                    doc,
                    textos_paginas,
                    it.get("pagina"),
                    titulo=it.get("titulo", ""),
                    autor=it.get("autor", ""),
                )
            if not p_fis or not (1 <= p_fis <= total_pags):
                continue
            it["pagina_pdf"] = int(p_fis)
            rec_path = os.path.join(dest_dir, f"{slug_v}_p{p_fis:02d}.pdf")
            if not os.path.exists(rec_path) or os.path.getsize(rec_path) < 2048:
                try:
                    out = fitz.open()
                    out.insert_pdf(doc, from_page=p_fis - 1, to_page=p_fis - 1)
                    out.save(rec_path, garbage=3, deflate=True)
                    out.close()
                    recortes_criados += 1
                except Exception:
                    continue
            pendentes.append((it, rec_path))

        doc.close()

    if not pendentes:
        return recortes_criados, 0

    # Aguardar sincronização em lote do Google Drive Desktop para os arquivos novos
    cache_url = {}
    caminhos_unicos = sorted({p for _, p in pendentes})
    deadline = time.time() + max(2, aguardar_sync_s if recortes_criados else 3)
    while time.time() < deadline:
        faltando = [p for p in caminhos_unicos if p not in cache_url]
        if not faltando:
            break
        for p in faltando:
            u = obter_url_pdf_drive(p, aguardar_s=0.5)
            if u:
                cache_url[p] = u
        if len(cache_url) < len(caminhos_unicos):
            time.sleep(1.0)

    vinculados = 0
    for it, p in pendentes:
        u = cache_url.get(p)
        if u:
            it["url_pdf"] = u
            vinculados += 1

    return recortes_criados, vinculados


if __name__ == "__main__":
    import json
    import sys
    dia_alvo = sys.argv[1] if len(sys.argv) > 1 else ""
    rev_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "revista.json")
    with open(rev_path, "r", encoding="utf-8") as f:
        rev = json.load(f)
    dias = rev.get("dias", {})
    chaves = [dia_alvo] if dia_alvo and dia_alvo in dias else [sorted(dias.keys())[-1]]
    for k in chaves:
        j = dias[k].get("jornais") or {}
        dt_ed = j.get("data_edicao") or k[:10]
        criados, vinc = gerar_recortes_para_manchetes(j.get("manchetes", []), dt_ed, perfil="diario")
        print(f"[Recortes] Dia {k} ({dt_ed}): {criados} recortes criados, {vinc} matérias/colunistas vinculados.")
    with open(rev_path, "w", encoding="utf-8") as f:
        json.dump(rev, f, ensure_ascii=False, indent=2)
