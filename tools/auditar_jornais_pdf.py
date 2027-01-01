#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/auditar_jornais_pdf.py
----------------------------
Auditor automático anti-OCR quebrado, anti-tradução literal e anti-lixo editorial
para o bloco `dias[*].jornais` da Faixa Oculta.

Complementa (não substitui) a conferência obrigatória feita por subagente contra
os PDFs reais: bloqueia publicação quando o bloco `jornais` ainda estiver em
`rascunho_fallback`, contiver ruído de OCR/Unicode estranho, traduções literais
erradas, anúncios/editais/legendas no lugar de títulos, autores genéricos de
colunistas, duplicações sistêmicas ou falta de carimbo `auditoria_subagente`.

Uso:
    python3 tools/auditar_jornais_pdf.py --dia 2026-12-30-noite
    python3 tools/auditar_jornais_pdf.py --json data/dias/2026-12-30-noite.json --strict
"""

import argparse
import datetime
import json
import os
import re
import sys

# Glitches típicos de Apple Vision OCR mal decodificado (caracteres vietnamitas/diacríticos raros em PT/EN)
REGEX_UNICODE_GLITCH = re.compile(
    r"[ẠạẢảẤấẦầẨẩẪẫẬậẮắẰằẲẳẴẵẶặẸẹẺẻẼẽẾếỀềỂểỄễỆệỈỉỊịỌọỎỏỐốỒồỔổỖỗỘộỚớỜờỞởỠỡỢợỤụỦủỨứỪừỬửỮữỰựỲỳỶỷỸỹ¿]"
)

# Erros clássicos de tradução literal / OCR que já apareceram em edições publicadas
PADROES_ERRO_TRADUCAO_OCR = [
    (r"\bGuardião dos EUA\b", "tradução literal do nome do jornal 'Guardian'"),
    (r"\barquivos de pão\b", "tradução literal de 'bread lines'"),
    (r"\bgreve dos EUA\b", "tradução literal de 'US strike'"),
    (r"\bpor centavo\b", "tradução errada de 'per cent'"),
    (r"\bdesde a sua tortura\b", "OCR/tradução errada de 'tenure' -> 'torture'"),
    (r"\bsua traficante\b", "tradução errada suspeita ('lookalike'/'impersonator')"),
    (r"\bpupparazi\b", "OCR/inglês vazado ('paparazzi')"),
    (r"\bAntómo Cuterres\b", "OCR quebrado ('António Guterres')"),
    (r"\bpime ou Diack\b", "OCR quebrado ('plume of black')"),
    (r"\bJusumcauon\b|\bargaidion\b|\baaversaries\b|\bDDoses\b|\bDDiness\b", "OCR severamente corrompido"),
    (r"\bIne de um ele isso aquilo\b", "tradução de gibberish OCR"),
    (r"\bMaiz afirmou que Cuba era um estoque\b", "OCR quebrado ('Waltz'/'stockpiling')"),
    (r"\bSue tike Mo o it\b|\bModos Man rom A test\b", "título gibberish de OCR"),
    (r"\bmercad ilegal\b", "typo/OCR ('mercado ilegal')"),
    (r"\b\d{4}202\d\b", "anos colados sem hífen/espaço (ex.: 20232026)"),
    (r"\bNova ferramenta de Al\b|\bcódigo de Al\b|\bferramenta de Al\b", "'Al' (ele) em vez de 'IA' (inteligência artificial)"),
    (r"\b(?:ALABAMA|US|EUA) DE AI\b|\bDE AI\b", "'AI' em inglês sem traduzir para 'IA'"),
    (r"^[0-9]\s+(?:Trump|Rússia|China|EUA|As autoridades|O presidente)\b", "bullet '•' reconhecido como dígito pelo OCR"),
]

# Palavras/trechos que indicam anúncio, expediente, edital, palavras cruzadas ou lixo de UI dentro de reportagem/editorial
PADROES_LIXO_EDITORIAL = [
    (r"\bPREGÃO ELETRÔNICO\b|\bUASG\s+\d+\b|\bAVISO DE EDITAL\b|\bLICITAÇÃO\s+\d+/\d{4}\b", "aviso de licitação misturado no texto"),
    (r"\bVENDAS EM BANCA\b.*R\$\s*\d+", "tabela de preço de banca misturada no texto"),
    (r"\bISSN\s+\d{4}-\d{3}[\dX]\b", "expediente/ISSN misturado no texto"),
    (r"\bPalavras cruzadas enigmáticas\b", "palavras cruzadas misturadas no texto"),
    (r"\bComa acionar o serviço funerário\b|\bFALECIMENTOS\b", "box de falecimentos misturado no texto"),
    (r"\bBaixe o aplicativo\b", "anúncio de aplicativo misturado no texto"),
    (r"\brenovou a área de jogos\b", "chamada promocional de jogos"),
    (r"\bAjude-nos a descobrir os fatos\b", "anúncio/promo institucional"),
    (r"\binternacionalizar sua empresa\?", "anúncio/e-book promocional"),
    (r"\bChanel J12\b|\bNa maior força está a suavidade\b", "anúncio comercial"),
    (r"\bDIRETOR-GERAL\s*\(INTERINO\)\s*:", "expediente da redação misturado no texto"),
    (r"\bpublicidade pmehub\b", "contatos de publicidade misturados no texto"),
]

TITULOS_GENERICOS_PROIBIDOS = {
    "opinião do globo",
    "opiniões e ideias",
    "opinião",
    "editorial",
    "editoriais",
    "coluna do estadão",
    "diário, página 4",
    "índice de empresas citadas em textos nesta edição",
    "notas e informações",
}

REGEX_CORTE_FINAL_TITULO = re.compile(
    r"(?:,\s*$|\s+-\s*$|\s+:$|\s+(?:e|é|o|a|os|as|um|uma|de|do|da|dos|das|em|no|na|para|com|que|sen:)$)",
    re.I,
)


def _norm_tit(s):
    s = re.sub(r"\s+", " ", str(s or "").strip().lower())
    s = re.sub(r"[^\w\s]", "", s)
    return s.strip()


def _detectar_ocr_quebrado_texto(texto):
    """Retorna lista curta de evidências de OCR quebrado (tokens mistos, excesso de consoantes, padrões sem sentido)."""
    achados = []
    if not texto:
        return achados
    m_uni = REGEX_UNICODE_GLITCH.findall(texto)
    if m_uni:
        amostra = "".join(sorted(set(m_uni))[:6])
        achados.append(f"glitches Unicode '{amostra}'")
    # Ligaduras de PDF não normalizadas
    if "ﬁ" in texto or "ﬂ" in texto:
        achados.append("ligaduras 'ﬁ'/'ﬂ' não normalizadas")
    # Tokens de OCR com case misto anômalo ou 3+ consoantes raras em inglês vazado
    toks = re.findall(r"[A-Za-zÀ-ÿ]{4,}", texto)
    anomalos = []
    for t in toks:
        if t.isupper() or t[0].isupper() and t[1:].islower():
            continue
        if re.search(r"[a-z]{2}[A-Z]{2}|[A-Z]{2}[a-z]{2,}", t):
            anomalos.append(t)
        elif re.search(r"[aeiou]{4,}|[bcdfghjklmnpqrstvwxyz]{5,}", t.lower()):
            anomalos.append(t)
    # Remove siglas/nomes conhecidos
    ignorar = {"iPhone", "iPad", "YouTube", "MacBook", "LinkedIn", "WhatsApp", "OpenAI", "DeepMind", "ByteDance", "MasterCard", "BlackRock", "Petrobras", "McKinsey", "McDonald", "Macron", "Peking", "Times", "States", "Straight", "Strength", "Through", "Thoughts", "Catchphrase", "Watch", "Match", "Switch", "Christmas"}
    anomalos = [a for a in anomalos if a not in ignorar and not re.match(r"^(?:http|www)", a, re.I)]
    if len(anomalos) >= 2:
        achados.append(f"tokens anômalos ({', '.join(anomalos[:4])})")
    # Palavras curtas em inglês misturadas com português sem tradução
    en_vazado = re.findall(r"\b(?:the|with|from|that|would|have|been|were|which|their|about|against|while|between|could|should|into|over)\b", texto.lower())
    if len(en_vazado) >= 4:
        achados.append(f"inglês vazado ({len(en_vazado)} marcadores)")
    return achados


def _checar_titulo_invalido(tit):
    t = re.sub(r"\s+", " ", str(tit or "").strip())
    if not t:
        return "título vazio"
    if t.lower() in TITULOS_GENERICOS_PROIBIDOS:
        return f"título genérico/inválido ('{t[:50]}')"
    if t.isupper() and len(t) <= 32 and len(t.split()) >= 2:
        return f"título em CAIXA ALTA suspeito de byline/retranca ('{t}')"
    if REGEX_CORTE_FINAL_TITULO.search(t):
        return f"título cortado/truncado ('{t[:65]}')"
    if re.search(r"^(?:•|“?Eles estavam todos contra nós)", t):
        return f"título parece citação/fragmento ('{t[:60]}')"
    if re.match(r"^Política\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]{3,}", t):
        return f"retranca colada no título ('{t[:60]}')"
    if re.search(r"[a-z]{5,}[A-Z][a-z]{3,}", t) or re.search(r"[a-z]{3,}de[a-z]{3,}(?:de|do|da|é|em)[a-z]{3,}", t):
        return f"palavras coladas sem espaço no título ('{t[:60]}')"
    return ""


def auditar_jornais(j_blk, d_id="", strict_subagente=False, hoje_iso=None):
    """
    Audita o dicionário `jornais` de uma edição diária.
    Retorna `(erros_criticos, avisos, resumo_dict)`.
    """
    erros = []
    avisos = []
    if not isinstance(j_blk, dict):
        return [f"[{d_id}] Bloco 'jornais' ausente ou inválido."], [], {}

    manchetes = j_blk.get("manchetes") or []
    destaques = j_blk.get("destaques") or []
    data_ref = str(j_blk.get("data_edicao") or hoje_iso or d_id[:10] or "")

    # 1. Carimbo de auditoria por subagente
    aud = j_blk.get("auditoria_subagente") or {}
    if aud.get("status") != "aprovado":
        msg = f"[{d_id}] jornais sem carimbo 'auditoria_subagente.status == \"aprovado\"' (revisão obrigatória por subagente)."
        if strict_subagente:
            erros.append(msg)
        else:
            avisos.append(msg)

    contagem_fallback = 0
    contagem_col_genericos = 0
    contagem_ocr_critico = 0

    for idx, m in enumerate(manchetes):
        j_nome = str(m.get("jornal") or f"jornal#{idx+1}")
        eh_rss = str(m.get("metodo_extracao") or "").startswith("rss_")
        prefixo = f"[{d_id} · {j_nome}]"

        # 2. Fallback bruto detectado
        status_cur = str(m.get("status_curadoria") or "")
        panorama = str(m.get("panorama_critico") or "").strip()
        if status_cur == "rascunho_fallback" or (not eh_rss and len(panorama) < 120):
            contagem_fallback += 1
            msg = f"{prefixo} panorama_critico ausente/curto ({len(panorama)} chars) — indício de fallback OCR bruto sem curadoria."
            if strict_subagente:
                erros.append(msg)
            else:
                avisos.append(msg)

        # 3. Data defasada do PDF
        pdf_priv = m.get("pdf_privado") or {}
        pdf_data = str(pdf_priv.get("data") or "")
        if pdf_data and re.match(r"^\d{4}-\d{2}-\d{2}$", pdf_data) and re.match(r"^\d{4}-\d{2}-\d{2}$", data_ref):
            try:
                delta = (datetime.date.fromisoformat(data_ref) - datetime.date.fromisoformat(pdf_data)).days
                if delta >= 2 and not m.get("edicao_atrasada_confirmada"):
                    erros.append(f"{prefixo} PDF defasado em {delta} dias ({pdf_data} vs edição {data_ref}) — pode contradizer jornais do dia.")
            except ValueError:
                pass

        # 4. Manchete principal
        manch = str(m.get("manchete") or "").strip()
        err_m = _checar_titulo_invalido(manch)
        if err_m:
            erros.append(f"{prefixo} manchete: {err_m}")
        for pat, motivo in PADROES_ERRO_TRADUCAO_OCR:
            if re.search(pat, manch, re.I):
                erros.append(f"{prefixo} manchete: {motivo} ('{manch[:65]}')")

        # 5. Editorial
        ed = m.get("editorial") or {}
        ed_tit = str(ed.get("titulo") or "").strip()
        ed_txt = " ".join(str(p) for p in (ed.get("texto") or []))
        if ed_tit:
            err_e = _checar_titulo_invalido(ed_tit)
            if err_e:
                erros.append(f"{prefixo} editorial: {err_e}")
            for pat, motivo in PADROES_ERRO_TRADUCAO_OCR:
                if re.search(pat, ed_tit + " " + ed_txt, re.I):
                    erros.append(f"{prefixo} editorial: {motivo}")
                    contagem_ocr_critico += 1
                    break
            for pat, motivo in PADROES_LIXO_EDITORIAL:
                if re.search(pat, ed_tit + " " + ed_txt, re.I):
                    erros.append(f"{prefixo} editorial: {motivo}")
                    break
            if "em seu posicionamento de hoje, a redação do" in ed_txt.lower():
                erros.append(f"{prefixo} editorial: texto boilerplate genérico.")
            gl = _detectar_ocr_quebrado_texto(ed_tit + " " + ed_txt)
            if gl:
                contagem_ocr_critico += 1
                avisos.append(f"{prefixo} editorial: {', '.join(gl)}")

        # 6. Colunistas
        cols = m.get("colunistas") or []
        titulos_cols = set()
        for ci, c in enumerate(cols):
            c_aut = str(c.get("autor") or "").strip()
            c_tit = str(c.get("titulo") or "").strip()
            c_tese = str(c.get("tese") or "").strip()
            if c_aut.lower().startswith("artigo / opinião"):
                contagem_col_genericos += 1
            err_c = _checar_titulo_invalido(c_tit)
            if err_c:
                erros.append(f"{prefixo} colunistas[{ci}]: {err_c}")
            for pat, motivo in PADROES_ERRO_TRADUCAO_OCR + PADROES_LIXO_EDITORIAL:
                if re.search(pat, c_tit + " " + c_tese, re.I):
                    erros.append(f"{prefixo} colunistas[{ci}]: {motivo} ('{c_tit[:55]}')")
                    break
            gl = _detectar_ocr_quebrado_texto(c_tit + " " + c_tese)
            if gl:
                avisos.append(f"{prefixo} colunistas[{ci}]: {', '.join(gl)}")
            if ed_tit and _norm_tit(c_tit) and _norm_tit(c_tit) == _norm_tit(ed_tit):
                avisos.append(f"{prefixo} colunistas[{ci}] duplica editorial ('{c_tit[:45]}')")
            titulos_cols.add(_norm_tit(c_tit))
            p_txt, p_pdf = str(c.get("pagina") or "").strip(), c.get("pagina_pdf")
            if p_txt.isdigit() and isinstance(p_pdf, int) and int(p_txt) != p_pdf:
                avisos.append(f"{prefixo} colunistas[{ci}] pagina={p_txt} != pagina_pdf={p_pdf}")

        # 7. Reportagens
        reps = m.get("reportagens") or []
        for ri, r in enumerate(reps):
            r_tit = str(r.get("titulo") or "").strip()
            r_ti = r.get("texto_integral") or r.get("texto") or []
            r_txt = " ".join(str(p) for p in r_ti)
            err_r = _checar_titulo_invalido(r_tit)
            if err_r:
                erros.append(f"{prefixo} rep[{ri}]: {err_r}")
            for pat, motivo in PADROES_ERRO_TRADUCAO_OCR:
                if re.search(pat, r_tit + " " + r_txt, re.I):
                    erros.append(f"{prefixo} rep[{ri}]: {motivo} ('{r_tit[:55]}')")
                    contagem_ocr_critico += 1
                    break
            for pat, motivo in PADROES_LIXO_EDITORIAL:
                if re.search(pat, r_tit + " " + r_txt, re.I):
                    erros.append(f"{prefixo} rep[{ri}]: {motivo} ('{r_tit[:55]}')")
                    break
            gl = _detectar_ocr_quebrado_texto(r_tit + " " + r_txt[:1500])
            if gl:
                if any("glitches Unicode" in g or "inglês vazado" in g or "tokens anômalos" in g for g in gl):
                    contagem_ocr_critico += 1
                avisos.append(f"{prefixo} rep[{ri}]: {', '.join(gl)}")
            p_txt, p_pdf = str(r.get("pagina") or "").strip(), r.get("pagina_pdf")
            if p_txt.isdigit() and isinstance(p_pdf, int) and int(p_txt) != p_pdf:
                avisos.append(f"{prefixo} rep[{ri}] pagina={p_txt} != pagina_pdf={p_pdf}")

        # Duplicação quádrupla (manchete == editorial)
        if manch and ed_tit and _norm_tit(manch) == _norm_tit(ed_tit):
            erros.append(f"{prefixo} manchete duplicada como título do editorial ('{manch[:55]}').")

    if contagem_col_genericos:
        msg = f"[{d_id}] {contagem_col_genericos} colunista(s) com autor genérico 'Artigo / Opinião · <Jornal>'."
        if strict_subagente:
            erros.append(msg)
        else:
            avisos.append(msg)

    # 8. Destaques cruzados
    for di, dst in enumerate(destaques):
        dtit = str(dst.get("titulo") or "").strip()
        dedit = str(dst.get("editoria") or "").strip().lower()
        dtxt = str(dst.get("texto") or "") + " " + " ".join(str(p) for p in (dst.get("texto_completo") or []))
        if re.search(r"moscou|ucrânia|guerra|armas|ataque|mísseis", dtit.lower()) and dedit in ("economia & mercados", "sociedade, ciência & cultura"):
            erros.append(f"[{d_id} · destaques[{di}]] editoria inconsistente ('{dst.get('editoria')}') para '{dtit[:55]}'.")
        for pat, motivo in PADROES_ERRO_TRADUCAO_OCR:
            if re.search(pat, dtit + " " + dtxt, re.I):
                erros.append(f"[{d_id} · destaques[{di}]] {motivo}.")
                break
        if len(dtit) > 100 and re.search(r"\b(Reino Unido|dos|das|de|do|com|para)$", dtit):
            erros.append(f"[{d_id} · destaques[{di}]] título parece truncado ('{dtit[:70]}').")

    resumo = {
        "jornais_total": len(manchetes),
        "jornais_fallback": contagem_fallback,
        "colunistas_genericos": contagem_col_genericos,
        "ocr_criticos": contagem_ocr_critico,
        "erros_criticos": len(erros),
        "avisos": len(avisos),
        "auditoria_subagente": aud.get("status") or "ausente",
    }
    return erros, avisos, resumo


def main():
    ap = argparse.ArgumentParser(description="Auditoria automática dos textos extraídos dos jornais em PDF")
    ap.add_argument("--json", default="data/revista.json", help="Caminho para data/revista.json ou shard de dia")
    ap.add_argument("--dia", default=None, help="ID do dia dentro de data/revista.json")
    ap.add_argument("--strict", action="store_true", help="Trata ausência de auditoria de subagente, fallback e autor genérico como erro bloqueante")
    args = ap.parse_args()

    with open(args.json, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "dias" in data:
        dias = data["dias"]
        d_id = args.dia or sorted(dias.keys())[-1]
        j_blk = (dias.get(d_id) or {}).get("jornais") or {}
    elif "jornais" in data:
        d_id = data.get("id") or os.path.basename(args.json)
        j_blk = data["jornais"]
    else:
        d_id = os.path.basename(args.json)
        j_blk = data

    erros, avisos, resumo = auditar_jornais(j_blk, d_id=d_id, strict_subagente=args.strict)

    print("=================================================================")
    print(f" AUDITORIA DE JORNAIS PDF · {d_id}")
    print("=================================================================")
    print(f" Jornais: {resumo.get('jornais_total')} | Fallback bruto: {resumo.get('jornais_fallback')} | Col. genéricos: {resumo.get('colunistas_genericos')} | OCR crítico: {resumo.get('ocr_criticos')}")
    print(f" Carimbo subagente: {resumo.get('auditoria_subagente')}")
    print(f" Erros críticos: {len(erros)} | Avisos: {len(avisos)}")
    print("-----------------------------------------------------------------")
    for e in erros[:40]:
        print(f"  [ERRO]  {e}")
    if len(erros) > 40:
        print(f"  ... e mais {len(erros) - 40} erro(s).")
    for a in avisos[:20]:
        print(f"  [AVISO] {a}")
    if len(avisos) > 20:
        print(f"  ... e mais {len(avisos) - 20} aviso(s).")
    print("=================================================================")
    sys.exit(1 if erros else 0)


if __name__ == "__main__":
    main()
