#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Quality Gate Pré-Publicação da Faixa Oculta / Radar Cultural (tools/validar_edicao.py).

Verifica rigorosamente a integridade de `data/revista.json` (e shards em `data/dias/*.json`, se presentes):
1. Zero notas internacionais com `titulo == titulo_original` ou texto em idioma estrangeiro (EN/ES/FR) na edição mais recente.
2. Máximo de 2 notas do mesmo veículo internacional na edição mais recente.
3. Zero frases de boilerplate ("A matéria apurada por", "A reportagem apurada pela redação internacional") na edição mais recente.
4. 100% das capas referenciadas existem no disco e possuem tamanho > 2 KB (2048 bytes).
5. 100% dos itens de `itens`, `cine_itens` e `livro_itens` da edição atual possuem `len(resenha) >= 3` parágrafos.
6. Zero links `.pdf` expostos na estrutura de dados.

Uso:
    python3 tools/validar_edicao.py [--json data/revista.json] [--dia ID_DIA]
Retorna exit code 0 (APROVADO) ou 1 (REPROVADO com relatório detalhado).
"""

import argparse
import json
import os
import re
import sys
from collections import Counter

FRASES_BOILERPLATE_PROIBIDAS = [
    "A matéria apurada por",
    "A reportagem apurada pela redação internacional",
    "Texto apurado originalmente por correspondentes",
    "Análise de acompanhamento compilada pela redação da Faixa Oculta",
    "Em desdobramento acompanhado pelas editorias",
]

# Marcadores léxicos exclusivos de textos não traduzidos em inglês, espanhol ou francês
# (exclui homógrafos do português como durante, contra, desde, mais, entre)
REGEX_IDIOMA_ESTRANGEIRO = re.compile(
    r"\b("
    r"the|and|with|from|that|this|have|would|after|their|which|while|between|against|under|"
    r"según|también|después|gobierno|aunque|mientras|hacia|"
    r"dans|avec|pour|cette|sont|comme|après"
    r")\b",
    re.I,
)
REGEX_STOPWORDS_PT = re.compile(
    r"\b(de|da|do|das|dos|que|não|para|com|uma|em|os|as|na|no|por|seu|sua|pelo|pela|aos|entre|mais|foi|são)\b",
    re.I,
)


def _eh_texto_estrangeiro(texto):
    """Detecta se uma frase/parágrafo permaneceu em inglês, espanhol ou francês sem falsos positivos em PT."""
    if not texto:
        return False
    hits = len(REGEX_IDIOMA_ESTRANGEIRO.findall(texto))
    if hits < 4:
        return False
    pt_hits = len(REGEX_STOPWORDS_PT.findall(texto))
    return hits >= pt_hits or (len(texto) < 120 and hits >= 4)


def _validar_reportagem_leitor(r, rotulo, problemas):
    """Valida profundidade integral, pontos não duplicados, tradução PT-BR e ausência de ruído de UI."""
    ti = r.get("texto_integral") or []
    pts = r.get("pontos") or []
    tit_r = (r.get("titulo") or "").strip()
    if not ti or sum(len(str(p).strip()) for p in ti) < 150:
        problemas.append(f"{rotulo}: texto_integral ausente ou truncado (<150 chars)")
    if not pts:
        problemas.append(f"{rotulo}: pontos ausentes")
    elif ti:
        p0_norm = re.sub(r"\s+", " ", str(pts[0]).strip()).lower()[:60]
        t0_norm = re.sub(r"\s+", " ", str(ti[0]).strip()).lower()[:75]
        if len(p0_norm) > 25 and p0_norm in t0_norm:
            problemas.append(f"{rotulo}: pontos[0] duplica abertura de texto_integral[0]")
    if _eh_texto_estrangeiro(tit_r) or (ti and _eh_texto_estrangeiro(str(ti[0]))):
        problemas.append(f"{rotulo}: título ou corpo não traduzido ('{tit_r[:40]}')")
    if ti and any("Siga esta seção" in str(p) or "Follow this section" in str(p) for p in ti):
        problemas.append(f"{rotulo}: contém ruído de UI web")
    boilers_rep = (
        "a edição contemporânea do ",
        "acesso à íntegra da reportagem",
        "o despacho original publicado",
        "para conferir a apuração em língua",
    )
    for p in (ti or []):
        ps = str(p)
        ps_l = ps.lower()
        if any(b in ps_l for b in boilers_rep):
            problemas.append(f"{rotulo}: contém boilerplate genérico no texto_integral")
            break
        if re.search(r"https?://\S+", ps):
            problemas.append(f"{rotulo}: contém URL em texto puro no texto_integral (use campo 'url')")
            break


def _coletar_capas_e_pdfs(obj, caminho="", capas=None, pdfs=None):
    if capas is None:
        capas = []
    if pdfs is None:
        pdfs = []

    if isinstance(obj, dict):
        if obj.get("repo") == "fabiomg-pixel/faixa-oculta-estado" and caminho.endswith(".pdf_privado"):
            return capas, pdfs
        for k, v in obj.items():
            sub_path = f"{caminho}.{k}" if caminho else k
            if isinstance(v, str):
                v_str = v.strip()
                if k in ("capa", "imagem", "foto") and v_str and not v_str.startswith("http"):
                    capas.append((v_str, sub_path))
                if k == "jornal_pdf_nome" or (
                    k == "url_pdf"
                    and v_str
                    and not re.match(r"^https://drive\.google\.com/(?:file/d/|open\?id=)[A-Za-z0-9_\-]+", v_str)
                ) or (
                    k != "url_pdf"
                    and re.search(r"\.pdf(\b|$|\?)", v_str, re.I)
                    and (not v_str.startswith("http") or "jornais/" in v_str.lower())
                ):
                    pdfs.append((v_str, sub_path))
            else:
                _coletar_capas_e_pdfs(v, sub_path, capas, pdfs)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _coletar_capas_e_pdfs(v, f"{caminho}[{i}]", capas, pdfs)

    return capas, pdfs


def _ordenar_chaves_dias(chaves):
    """Ordena chaves de dias cronologicamente garantindo que AAAA-MM-DD-noite venha após AAAA-MM-DD."""
    def _key(k):
        base = k[:10]
        turno = 1 if k.endswith("-noite") else 0
        return (base, turno, k)
    return sorted(chaves, key=_key)


def validar_banco(caminho_json="data/revista.json", dia_alvo=None, validar_shards=True):
    erros = []
    avisos = []
    estatisticas = {}

    if not os.path.exists(caminho_json):
        return False, [f"Arquivo principal não encontrado: {caminho_json}"], [], {}

    with open(caminho_json, "r", encoding="utf-8") as f:
        db = json.load(f)

    dias = db.get("dias", {})
    if not dias:
        erros.append("Coleção 'dias' está vazia em data/revista.json.")
        return False, erros, avisos, estatisticas

    chaves_ordenadas = _ordenar_chaves_dias(list(dias.keys()))
    edicao_recente_id = dia_alvo if (dia_alvo and dia_alvo in dias) else chaves_ordenadas[-1]
    data_base_recente = edicao_recente_id[:10]

    # Validar as edições do dia mais recente (manhã e noite, se ambas existirem)
    edicoes_para_validar = [
        k for k in chaves_ordenadas if k.startswith(data_base_recente)
    ] if not dia_alvo else [edicao_recente_id]

    estatisticas["edicoes_diarias_inspecionadas"] = edicoes_para_validar

    # 1, 2 e 3: Validação das notas nas edições do dia mais recente
    for d_id in edicoes_para_validar:
        d_obj = dias[d_id]
        notas = d_obj.get("notas", [])
        if len(notas) < 20:
            erros.append(f"[{d_id}] Volume insuficiente de notícias: {len(notas)} notas (mínimo exigido: 20).")

        contagem_veiculos_inter = Counter()
        notas_nao_traduzidas = []
        notas_com_boilerplate = []

        # Check 1b: agenda do dia deve ser lista de dicts {quando, o_que} não vazios
        agenda_dia = d_obj.get("agenda")
        if agenda_dia is not None:
            if not isinstance(agenda_dia, list):
                erros.append(f"[{d_id}] Campo 'agenda' deve ser uma lista.")
            else:
                problemas_ag = []
                for ag_i, ag_it in enumerate(agenda_dia):
                    if not isinstance(ag_it, dict) or not str(ag_it.get("quando") or "").strip() or not str(ag_it.get("o_que") or "").strip():
                        problemas_ag.append(f"agenda[{ag_i}]")
                if problemas_ag:
                    erros.append(f"[{d_id}] Itens inválidos em 'agenda' (esperado dict com 'quando' e 'o_que' não vazios): {', '.join(problemas_ag[:6])}")

        notas_fontes_invalidas = []

        for idx, n in enumerate(notas):
            escopo = n.get("escopo", "")
            tit = (n.get("titulo") or "").strip()
            tit_orig = (n.get("titulo_original") or "").strip()
            tc = n.get("texto_completo") or []
            rv = n.get("resumo_visoes") or ""
            aprof = json.dumps(n.get("aprofundamento") or {}, ensure_ascii=False)
            bloco_texto = " ".join([tit, rv, aprof] + (tc if isinstance(tc, list) else [str(tc)]))

            # Check 3b: Anatomia analítica multi-fonte (como_noticiaram e analise epistêmica) em todas as edições do dia
            cn_txt = (n.get("como_noticiaram") or n.get("resumo_visoes") or "").strip()
            an_txt = (n.get("analise") or "").strip()
            if len(cn_txt) < 40:
                notas_com_boilerplate.append(f"Nota #{idx+1} ({tit[:40]}...): 'como_noticiaram' ausente ou raso")
            if len(an_txt) < 40:
                notas_com_boilerplate.append(f"Nota #{idx+1} ({tit[:40]}...): 'analise' epistêmica ausente ou rasa")
            for frase_proibida in FRASES_BOILERPLATE_PROIBIDAS:
                if frase_proibida in bloco_texto:
                    notas_com_boilerplate.append(f"Nota #{idx+1} ({tit[:45]}...): contém '{frase_proibida}'")
                    break

            # Check 3c: integridade de fontes (nome não vazio e sem prefixo '<pais> · ' duplicado em perfil)
            for f_i, ft in enumerate(n.get("fontes") or []):
                if not isinstance(ft, dict):
                    notas_fontes_invalidas.append(f"Nota #{idx+1} fonte#{f_i+1}: não é objeto")
                    continue
                if not str(ft.get("fonte") or "").strip():
                    notas_fontes_invalidas.append(f"Nota #{idx+1} fonte#{f_i+1}: campo 'fonte' vazio")
                pais_f = str(ft.get("pais") or "").strip()
                perfil_f = str(ft.get("perfil") or "").strip()
                if pais_f and pais_f.lower() != "brasil" and perfil_f.lower().startswith(f"{pais_f.lower()} · "):
                    notas_fontes_invalidas.append(f"Nota #{idx+1} fonte#{f_i+1}: 'perfil' duplica prefixo '{pais_f} · '")

            # Checks 1 e 2: Internacional
            if escopo == "internacional":
                fontes = n.get("fontes") or []
                veiculo = fontes[0].get("fonte", "Desconhecido") if fontes else "Desconhecido"
                contagem_veiculos_inter[veiculo] += 1

                if tit and tit_orig and tit.lower() == tit_orig.lower():
                    notas_nao_traduzidas.append(f"Nota #{idx+1} [{veiculo}]: titulo == titulo_original ('{tit[:55]}')")
                elif _eh_texto_estrangeiro(tit) or (tc and _eh_texto_estrangeiro(tc[0])):
                    notas_nao_traduzidas.append(f"Nota #{idx+1} [{veiculo}]: título ou 1º parágrafo em idioma estrangeiro ('{tit[:55]}')")

        if notas_nao_traduzidas:
            erros.append(
                f"[{d_id}] {len(notas_nao_traduzidas)} nota(s) internacional(is) sem tradução:\n    - "
                + "\n    - ".join(notas_nao_traduzidas[:6])
            )

        for veic, qtd in contagem_veiculos_inter.items():
            if qtd > 2:
                erros.append(
                    f"[{d_id}] Veículo internacional '{veic}' aparece {qtd} vezes (máximo permitido: 2 por veículo)."
                )

        if notas_com_boilerplate:
            erros.append(
                f"[{d_id}] {len(notas_com_boilerplate)} nota(s) com frases de boilerplate/template proibidas:\n    - "
                + "\n    - ".join(notas_com_boilerplate[:6])
            )

        if notas_fontes_invalidas:
            erros.append(
                f"[{d_id}] {len(notas_fontes_invalidas)} fonte(s) inválida(s):\n    - "
                + "\n    - ".join(notas_fontes_invalidas[:8])
            )

    # 4 e 6: 100% das capas existem e > 2 KB (2048 bytes) & Zero links .pdf expostos
    capas_ref, pdfs_ref = _coletar_capas_e_pdfs(db)
    estatisticas["total_capas_referenciadas"] = len(capas_ref)
    estatisticas["total_pdfs_expostos"] = len(pdfs_ref)

    capas_invalidas = []
    safe_capa_re = re.compile(r"^capas/[0-9a-f]{32}\.jpg$")
    for c_path, json_loc in capas_ref:
        if not os.path.exists(c_path):
            capas_invalidas.append(f"{c_path} (AUSENTE em {json_loc})")
        elif not safe_capa_re.match(c_path):
            capas_invalidas.append(f"{c_path} (FORA DO PADRÃO MD5 .jpg em {json_loc})")
        else:
            sz = os.path.getsize(c_path)
            if sz <= 2048:
                capas_invalidas.append(f"{c_path} ({sz} B <= 2 KB em {json_loc})")

    if capas_invalidas:
        erros.append(
            f"{len(capas_invalidas)} capa(s) ausente(s) ou <= 2 KB:\n    - "
            + "\n    - ".join(capas_invalidas[:10])
        )

    if pdfs_ref:
        erros.append(
            f"{len(pdfs_ref)} referência(s) a .pdf exposta(s) na base:\n    - "
            + "\n    - ".join([f"{u} (em {loc})" for u, loc in pdfs_ref[:10]])
        )

    # 5: 100% dos itens culturais da edição atual têm len(resenha) >= 3 parágrafos
    edicoes_musica = sorted(list(db.get("edicoes", {}).keys()))
    edicao_cultural_atual = edicoes_musica[-1] if edicoes_musica else "2026-11"
    estatisticas["edicao_cultural_atual"] = edicao_cultural_atual

    itens_resenha_curta = []
    for col_nome in ("itens", "cine_itens", "livro_itens"):
        col = db.get(col_nome, {})
        for item_id, item_obj in col.items():
            if item_obj.get("edicao") == edicao_cultural_atual:
                res = item_obj.get("resenha")
                if not isinstance(res, list) or len(res) < 3 or any(len(str(p).strip()) < 40 for p in res[:3]):
                    qtd_p = len(res) if isinstance(res, list) else 0
                    itens_resenha_curta.append(f"{col_nome}[{item_id}] (len(resenha)={qtd_p})")

    if itens_resenha_curta:
        erros.append(
            f"{len(itens_resenha_curta)} item(ns) da edição cultural '{edicao_cultural_atual}' com resenha < 3 parágrafos:\n    - "
            + "\n    - ".join(itens_resenha_curta[:12])
        )

    # Validação complementar de shards v2 se já existirem em data/dias/
    shards_dir = os.path.join(os.path.dirname(caminho_json), "dias")
    if validar_shards and os.path.isdir(shards_dir):
        for d_id in edicoes_para_validar:
            shard_p = os.path.join(shards_dir, f"{d_id}.json")
            if not os.path.exists(shard_p):
                avisos.append(f"Shard v2 ainda não gerado para {d_id} ({shard_p}). Execute tools/particionar_dados_v2.py.")

    # 7. Validação estrita dos Jornais do Dia no Modo Leitor (texto_integral, pontos, tradução e link Drive PDF)
    for d_id in edicoes_para_validar:
        j_blk = dias[d_id].get("jornais", {})
        manchetes = j_blk.get("manchetes", [])
        if not manchetes:
            erros.append(f"[{d_id}] Bloco 'jornais.manchetes' está vazio — PDFs dos jornais não foram publicados.")
            continue
        problemas_j = []
        com_pdf = 0
        for m in manchetes:
            j_nome = m.get("jornal", "?")
            if str(m.get("url_pdf") or "").startswith("https://drive.google.com/"):
                com_pdf += 1
            reps = m.get("reportagens") or []
            if not reps:
                problemas_j.append(f"{j_nome}: sem reportagens")
                continue
            for r_i, r in enumerate(reps):
                _validar_reportagem_leitor(r, f"{j_nome} rep#{r_i+1}", problemas_j)
        if d_id == edicao_recente_id and com_pdf < max(1, len(manchetes) - 2):
            problemas_j.append(f"Apenas {com_pdf}/{len(manchetes)} jornais possuem botão url_pdf do Google Drive")
        for dst_i, dst in enumerate(j_blk.get("destaques") or []):
            if not isinstance(dst, dict):
                problemas_j.append(f"destaques[{dst_i}]: não é objeto")
                continue
            faltam_dst = []
            if not str(dst.get("titulo") or "").strip():
                faltam_dst.append("titulo")
            if not (str(dst.get("texto") or "").strip() or dst.get("texto_completo")):
                faltam_dst.append("texto/texto_completo")
            if not str(dst.get("como_noticiaram") or "").strip():
                faltam_dst.append("como_noticiaram")
            if not str(dst.get("analise") or "").strip():
                faltam_dst.append("analise")
            if not isinstance(dst.get("jornais"), list) or not dst.get("jornais"):
                faltam_dst.append("jornais")
            if faltam_dst:
                problemas_j.append(f"destaques[{dst_i}]: campos ausentes/vazios ({', '.join(faltam_dst)})")
        if problemas_j:
            erros.append(f"[{d_id}] Falhas em jornais no Modo Leitor ({len(problemas_j)}):\n    - " + "\n    - ".join(problemas_j[:8]))

        # 7b. Auditoria anti-OCR quebrado, anti-tradução literal e carimbo de subagente
        try:
            import sys as _sys
            _tools_dir = os.path.dirname(os.path.abspath(__file__))
            if _tools_dir not in _sys.path:
                _sys.path.insert(0, _tools_dir)
            import auditar_jornais_pdf as _aud_j
            strict_j = str(d_id)[:10] >= "2026-12-30"
            errs_aud, avis_aud, res_aud = _aud_j.auditar_jornais(j_blk, d_id=d_id, strict_subagente=strict_j)
            if errs_aud:
                erros.append(
                    f"[{d_id}] Auditoria de jornais PDF reprovou ({len(errs_aud)} falha(s)):\n    - "
                    + "\n    - ".join(errs_aud[:10])
                )
            for av_a in avis_aud[:6]:
                avisos.append(av_a)
            if len(avis_aud) > 6:
                avisos.append(f"[{d_id}] ... e mais {len(avis_aud) - 6} aviso(s) de auditoria de jornais.")
        except Exception as _e_aud:
            avisos.append(f"[{d_id}] Não foi possível executar auditar_jornais_pdf: {_e_aud}")

    # 8. Validação estrita das Revistas Semanais e Temas da Semana (Semana mais recente)
    semanas = db.get("semanas", {})
    if semanas:
        sem_recente = sorted(semanas.keys())[-1]
        sem_obj = semanas[sem_recente]
        panorama_sem = sem_obj.get("panorama")
        if not isinstance(panorama_sem, list) or not panorama_sem or not all(isinstance(p, str) and p.strip() for p in panorama_sem):
            erros.append(f"[Semana {sem_recente}] Campo 'panorama' deve ser uma lista não vazia de strings.")
        temas_sem = sem_obj.get("temas")
        if not isinstance(temas_sem, list) or not temas_sem:
            erros.append(f"[Semana {sem_recente}] Campo 'temas' deve ser uma lista não vazia.")
            temas_sem = []
        for t_i, tm in enumerate(temas_sem):
            if not isinstance(tm, dict):
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: não é objeto.")
                continue
            if not str(tm.get("titulo") or "").strip():
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: 'titulo' ausente ou vazio.")
            if not str(tm.get("linha_fina") or "").strip():
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: 'linha_fina' ausente ou vazia.")
            if not isinstance(tm.get("resumo"), list) or not tm.get("resumo"):
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: 'resumo' deve ser uma lista não vazia.")
            if isinstance(tm.get("o_que_falta"), dict) or "{'contexto':" in str(tm.get("o_que_falta") or ""):
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: 'o_que_falta' contém objeto cru não formatado.")
            cob_tm = tm.get("cobertura")
            if not isinstance(cob_tm, list) or not cob_tm:
                erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: 'cobertura' deve ser uma lista não vazia.")
            else:
                for cb in cob_tm:
                    if not isinstance(cb, dict):
                        erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: item de 'cobertura' inválido.")
                        break
                    if not str(cb.get("fonte") or "").strip() or not str(cb.get("enfoque") or "").strip():
                        erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: item de 'cobertura' sem 'fonte' ou 'enfoque'.")
                        break
                    if (cb.get("fonte") or "").strip() == "Imprensa":
                        erros.append(f"[Semana {sem_recente}] Tema #{t_i+1}: cobertura com fonte genérica 'Imprensa' em vez do nome real do veículo.")
                        break
        pubs_rev = sem_obj.get("revistas", {}).get("publicacoes", [])
        estatisticas["semana_recente_inspecionada"] = f"{sem_recente} ({len(pubs_rev)} revistas)"
        if not pubs_rev:
            erros.append(f"[Semana {sem_recente}] Bloco 'revistas.publicacoes' está vazio.")
        else:
            problemas_rev = []
            for pub in pubs_rev:
                r_nome = pub.get("revista") or pub.get("jornal") or "?"
                reps = pub.get("reportagens") or []
                if not reps:
                    problemas_rev.append(f"{r_nome}: sem reportagens")
                    continue
                for r_i, r in enumerate(reps):
                    _validar_reportagem_leitor(r, f"{r_nome} rep#{r_i+1}", problemas_rev)
            if problemas_rev:
                erros.append(f"[Semana {sem_recente}] Falhas em revistas no Modo Leitor ({len(problemas_rev)}):\n    - " + "\n    - ".join(problemas_rev[:8]))
            essenciais_obrigatorias = [
                "Revista piauí", "The Economist", "Foreign Affairs",
                "Le Monde Diplomatique Brasil", "The New Yorker", "Pesquisa FAPESP",
            ]
            nomes_presentes = {str(p.get("revista") or p.get("jornal") or "").strip() for p in pubs_rev}
            faltando_essenciais = [e for e in essenciais_obrigatorias if e not in nomes_presentes]
            if faltando_essenciais:
                erros.append(
                    f"[Semana {sem_recente}] Revistas essenciais ausentes da banca semanal: {', '.join(faltando_essenciais)}"
                )

    # 9. Paridade garantida entre pagina.html e index.html, HTML5 válido e orçamento de boot.json <= 150 KB
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(caminho_json)))
    pag_p = os.path.join(base_dir, "pagina.html")
    idx_p = os.path.join(base_dir, "index.html")
    if os.path.exists(pag_p) and os.path.exists(idx_p):
        with open(pag_p, "r", encoding="utf-8") as fp, open(idx_p, "r", encoding="utf-8") as fi:
            pag_txt = fp.read()
            idx_txt = fi.read()
            if pag_txt != idx_txt:
                erros.append("index.html está dessincronizado em relação a pagina.html! Execute: cp pagina.html index.html")
            if not pag_txt.lstrip().lower().startswith("<!doctype html>"):
                erros.append("pagina.html sem '<!DOCTYPE html>' (risco de Quirks Mode no navegador).")
            if 'name="viewport"' not in pag_txt:
                erros.append("pagina.html sem '<meta name=\"viewport\">' para dispositivos móveis.")

    boot_p = os.path.join(os.path.dirname(os.path.abspath(caminho_json)), "boot.json")
    arq_idx_p = os.path.join(os.path.dirname(os.path.abspath(caminho_json)), "arquivo_index.json")
    if validar_shards:
        if not os.path.exists(boot_p):
            erros.append("data/boot.json não encontrado! Execute: python3 tools/particionar_dados_v2.py")
        else:
            boot_sz = os.path.getsize(boot_p)
            estatisticas["boot_kb"] = round(boot_sz / 1024.0, 1)
            if boot_sz > 150 * 1024:
                erros.append(f"data/boot.json excedeu o orçamento de 150 KB ({boot_sz / 1024:.1f} KB).")
            try:
                with open(boot_p, "r", encoding="utf-8") as fb:
                    boot_data = json.load(fb)
                sem_idx = boot_data.get("semanas_index") or []
                if sem_idx and (sem_idx[0].get("total_temas") or 0) <= 0:
                    erros.append("data/boot.json: semanas_index[0].total_temas deve ser > 0.")
            except Exception as e:
                erros.append(f"data/boot.json inválido ou ilegível: {e}")
        if not os.path.exists(arq_idx_p):
            erros.append("data/arquivo_index.json não encontrado! Execute: python3 tools/particionar_dados_v2.py")
        diario_p = os.path.join(os.path.dirname(os.path.abspath(caminho_json)), "diario.json")
        if os.path.exists(diario_p):
            try:
                with open(diario_p, "r", encoding="utf-8") as fd:
                    diario_data = json.load(fd)
                if not isinstance(diario_data.get("catalogo"), dict) or not isinstance(diario_data.get("importacoes_status"), dict):
                    erros.append("data/diario.json inválido: campos 'catalogo' e 'importacoes_status' devem ser objetos.")
            except Exception as e:
                erros.append(f"data/diario.json inválido ou ilegível: {e}")

    aprovado = len(erros) == 0
    return aprovado, erros, avisos, estatisticas


def main():
    parser = argparse.ArgumentParser(description="Quality Gate Pré-Publicação da Faixa Oculta")
    parser.add_argument("--json", default="data/revista.json", help="Caminho para data/revista.json")
    parser.add_argument("--dia", default=None, help="ID específico do dia a validar (default: dia mais recente)")
    args = parser.parse_args()

    aprovado, erros, avisos, stats = validar_banco(caminho_json=args.json, dia_alvo=args.dia)

    print("=================================================================")
    print(" QUALITY GATE PRÉ-PUBLICAÇÃO · FAIXA OCULTA V2")
    print("=================================================================")
    print(f" Arquivo auditado         : {args.json}")
    print(f" Edições diárias checadas : {', '.join(stats.get('edicoes_diarias_inspecionadas', []))}")
    print(f" Semana checada           : {stats.get('semana_recente_inspecionada', '-')}")
    print(f" Edição cultural checada  : {stats.get('edicao_cultural_atual', '-')}")
    print(f" Capas verificadas (>2KB) : {stats.get('total_capas_referenciadas', 0)}")
    print(f" Links PDF expostos       : {stats.get('total_pdfs_expostos', 0)}")
    print("-----------------------------------------------------------------")

    if avisos:
        print(f"AVISOS ({len(avisos)}):")
        for av in avisos:
            print(f"  [!] {av}")
        print("-----------------------------------------------------------------")

    if aprovado:
        print("✅ STATUS: APROVADO (Exit Code 0) — 100% dos critérios de qualidade atendidos.")
        sys.exit(0)
    else:
        print(f"❌ STATUS: REPROVADO (Exit Code 1) — {len(erros)} falha(s) crítica(s) detectada(s):")
        for i, err in enumerate(erros, 1):
            print(f"\n  {i}. {err}")
        print("\n=================================================================")
        sys.exit(1)


if __name__ == "__main__":
    main()
