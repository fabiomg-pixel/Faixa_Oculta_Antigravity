#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Preparador de Insumos Locais para Curadoria Nativa no Antigravity (Zero API Key Externa).

Modos:
  --checar-status   : Verifica se o turno atual e a edição cultural mensal já estão publicados e curados pelo Antigravity.
                      Retorna JSON no stdout com {"precisa_rodar": bool, "precisa_cultura_mensal": bool, ...}.
  --coletar         : Coleta feeds RSS contemporâneos (sem API externa) e extrai os PDFs do Beeper
                      (PyMuPDF / Apple Vision OCR) gravando:
                        - data/insumos_agente_rss.json
                        - data/beeper_digest_diario.json
                        - data/beeper_digest_semana.json (quando na janela da Semana)
                        - data/insumos_agente_cultura.json (quando precisa_cultura_mensal=true)
  --coletar-cultura : Coleta insumos culturais contemporâneos (Música, Cinema, Livros) sem API externa
                      em data/insumos_agente_cultura.json e extrai suplementos culturais do Beeper.
"""

import datetime
import json
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_DIR, "tools"))


def obter_turno_brt():
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    data_iso = agora.strftime("%Y-%m-%d")
    hora = agora.hour
    if 5 <= hora < 17:
        return data_iso, "manha", agora
    if hora >= 17:
        return f"{data_iso}-noite", "noite", agora
    ontem = (agora - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    return f"{ontem}-noite", "noite", agora


def _avaliar_cultura_mensal(mes_iso):
    requisitos = [
        ("musica", 35),
        ("cinema", 25),
        ("livros", 20),
    ]
    pendencias = []
    for eixo, minimo in requisitos:
        shard_path = os.path.join(BASE_DIR, "data", "cultura", f"{eixo}_{mes_iso}.json")
        if not os.path.exists(shard_path):
            pendencias.append(f"{eixo}_{mes_iso}.json ausente")
            continue
        try:
            with open(shard_path, "r", encoding="utf-8") as f:
                c = json.load(f)
            itens = c.get("itens") or {}
            ed = c.get("edicao") or {}
            if len(itens) < minimo:
                pendencias.append(f"{eixo} tem {len(itens)} itens (< {minimo})")
            if not (ed.get("destaque_autor") or ed.get("retrato_autor")):
                pendencias.append(f"{eixo} sem destaque_autor")
        except Exception as e:
            pendencias.append(f"erro em {eixo}_{mes_iso}.json: {e}")

    if pendencias:
        return True, f"Cultura mensal {mes_iso} pendente: " + "; ".join(pendencias)
    return False, f"Edições culturais de {mes_iso} (Música, Cinema, Livros) já publicadas e íntegras."


def checar_status():
    doc_id, turno, agora = obter_turno_brt()
    mes_iso = agora.strftime("%Y-%m")
    dia_path = os.path.join(BASE_DIR, "data", "dias", f"{doc_id}.json")
    revista_path = os.path.join(BASE_DIR, "data", "revista.json")
    precisa = False
    motivo = "Edição já publicada e validada."

    if not os.path.exists(dia_path):
        precisa = True
        motivo = f"Edição {doc_id} ainda não existe localmente."
    else:
        try:
            with open(dia_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            notas = d.get("notas") or []
            jornais = (d.get("jornais") or {}).get("manchetes") or []
            modelo = d.get("curadoria_modelo") or ""

            import validar_edicao

            aprovado_dia, erros_dia, _, stats_dia = validar_edicao.validar_banco(
                caminho_json=revista_path,
                dia_alvo=doc_id,
                validar_shards=True,
            )
            ed_inspecionadas = stats_dia.get("edicoes_diarias_inspecionadas") or []

            j_blk_cur = d.get("jornais") or {}
            aud_j_ok = (j_blk_cur.get("auditoria_subagente") or {}).get("status") == "aprovado"
            fallbacks_j = sum(
                1 for m in jornais
                if m.get("status_curadoria") == "rascunho_fallback"
                or (not str(m.get("metodo_extracao") or "").startswith("rss_") and len(str(m.get("panorama_critico") or "").strip()) < 120)
            )
            jornais_precisam_sub = (not aud_j_ok) or fallbacks_j > 0

            if doc_id not in ed_inspecionadas:
                precisa = True
                motivo = f"Edição {doc_id} ainda não foi gravada em data/revista.json."
            elif len(notas) < 20:
                precisa = True
                motivo = f"Edição {doc_id} tem {len(notas)} notas (esperado 20 a 22 blocos densos)."
            elif len(jornais) < 6:
                precisa = True
                motivo = f"Jornais de {doc_id} incompletos ({len(jornais)} < 6)."
            elif jornais_precisam_sub:
                precisa = True
                motivo = f"Jornais de {doc_id} exigem conferência/reescrita por subagente ({fallbacks_j} em fallback bruto; auditoria={'aprovado' if aud_j_ok else 'ausente'})."
            elif not aprovado_dia:
                precisa = True
                motivo = f"Edição {doc_id} reprovou no Quality Gate: {erros_dia[0] if erros_dia else 'falha desconhecida'}"
            else:
                motivo = f"Edição {doc_id} já publicada e validada ({modelo or 'padrão denso'})."
        except Exception as e:
            precisa = True
            jornais_precisam_sub = True
            motivo = f"Erro ao validar {dia_path}: {e}"

    precisa_cultura, motivo_cultura = _avaliar_cultura_mensal(mes_iso)
    if precisa_cultura:
        if precisa:
            motivo = f"{motivo} | {motivo_cultura}"
        else:
            precisa = True
            motivo = motivo_cultura

    res = {
        "doc_id": doc_id,
        "turno": turno,
        "mes_iso": mes_iso,
        "agora_brt": agora.strftime("%Y-%m-%d %H:%M:%S"),
        "precisa_rodar": precisa,
        "jornais_precisam_subagente": locals().get("jornais_precisam_sub", True),
        "motivo": motivo,
        "precisa_cultura_mensal": precisa_cultura,
        "motivo_cultura_mensal": motivo_cultura,
        "janela_semana": agora.weekday() in (3, 4, 5, 6) and (agora.weekday() != 3 or agora.hour >= 17),
    }
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def coletar_cultura(executar_beeper=True):
    os.environ["FAIXA_SEM_API_EXTERNA"] = "1"
    _, _, agora = obter_turno_brt()
    mes_iso = agora.strftime("%Y-%m")
    print(f"[InsumosAgente] Coletando insumos culturais de {mes_iso} sem API externa...", flush=True)

    import coletor_cultural_v2 as ccv2

    musica = ccv2.coletar_safra_musica_v2(max_itens=45, baixar_capas=False)
    cinema = ccv2.coletar_safra_cinema_v2(max_itens=35, baixar_capas=False)
    livros = ccv2.coletar_safra_livros_v2(max_itens=30, baixar_capas=False)

    out_cult = {
        "mes_iso": mes_iso,
        "coletado_em": agora.strftime("%Y-%m-%d %H:%M:%S"),
        "totais": {
            "musica": len(musica),
            "cinema": len(cinema),
            "livros": len(livros),
        },
        "musica": musica,
        "cinema": cinema,
        "livros": livros,
    }
    cult_path = os.path.join(BASE_DIR, "data", "insumos_agente_cultura.json")
    with open(cult_path, "w", encoding="utf-8") as f:
        json.dump(out_cult, f, ensure_ascii=False, indent=2)
    print(
        f"[InsumosAgente] Insumos culturais salvos em {cult_path} "
        f"({len(musica)} música, {len(cinema)} cinema, {len(livros)} livros).",
        flush=True,
    )

    if executar_beeper:
        env = os.environ.copy()
        env["FAIXA_SEM_API_EXTERNA"] = "1"
        subprocess.run(
            [sys.executable, os.path.join(BASE_DIR, "tools", "processar_jornais_beeper.py"), "--perfil", "cultura", "--pages", "12"],
            cwd=BASE_DIR,
            env=env,
            check=False,
        )
    return 0


def coletar(somente_rss=False):
    os.environ["FAIXA_SEM_API_EXTERNA"] = "1"
    doc_id, turno, agora = obter_turno_brt()
    print(f"[InsumosAgente] Coletando insumos locais para {doc_id} ({turno}) sem API externa...", flush=True)

    import boletim_nuvem as bn

    itens = bn.coletar_noticias_rss()
    elegiveis = [it for it in itens if not bn._eh_item_proibido_hoje(it)]
    def _eh_int(it):
        return it.get("canal", "") in bn.FEEDS_INTERNACIONAIS

    nacionais = bn.preparar_candidatos_balanceados(
        [it for it in elegiveis if not _eh_int(it)],
        max_por_veiculo=8,
        total_max=75,
    )
    internacionais = bn.preparar_candidatos_balanceados(
        [it for it in elegiveis if _eh_int(it)],
        max_por_veiculo=6,
        total_max=75,
    )

    # Raspar primeiros parágrafos em paralelo para permitir checagem factual multi-fonte real
    from concurrent.futures import ThreadPoolExecutor

    def _enriquecer_leve(it):
        ps = bn._enriquecer_paragrafos_item(it)
        return {
            "veiculo": it.get("veiculo"),
            "canal": it.get("canal", ""),
            "titulo": it.get("titulo"),
            "descricao": (it.get("descricao") or "")[:360],
            "paragrafos": [p[:450] for p in (ps or [])[:4]],
            "acesso": "Texto completo aberto." if len(ps or []) >= 2 else "Acesso restrito ou resumo de agência.",
            "url": it.get("url"),
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        nac_enriq = [{"idx": i, **d} for i, d in enumerate(pool.map(_enriquecer_leve, nacionais[:65]))]
        int_enriq = [{"idx": i, **d} for i, d in enumerate(pool.map(_enriquecer_leve, internacionais[:65]))]

    out_rss = {
        "doc_id": doc_id,
        "turno": turno,
        "coletado_em": agora.strftime("%Y-%m-%d %H:%M:%S"),
        "total_bruto": len(itens),
        "nacionais": nac_enriq,
        "internacionais": int_enriq,
    }
    rss_path = os.path.join(BASE_DIR, "data", "insumos_agente_rss.json")
    with open(rss_path, "w", encoding="utf-8") as f:
        json.dump(out_rss, f, ensure_ascii=False, indent=2)
    print(f"[InsumosAgente] RSS enriquecido salvo em {rss_path} ({len(out_rss['nacionais'])} nac, {len(out_rss['internacionais'])} int).", flush=True)

    if not somente_rss:
        env = os.environ.copy()
        env["FAIXA_SEM_API_EXTERNA"] = "1"
        subprocess.run(
            [sys.executable, os.path.join(BASE_DIR, "tools", "processar_jornais_beeper.py"), "--perfil", "diario", "--pages", "64"],
            cwd=BASE_DIR,
            env=env,
            check=False,
        )

        if agora.weekday() in (3, 4, 5, 6) and (agora.weekday() != 3 or agora.hour >= 17):
            subprocess.run(
                [sys.executable, os.path.join(BASE_DIR, "tools", "processar_jornais_beeper.py"), "--perfil", "semana", "--pages", "64"],
                cwd=BASE_DIR,
                env=env,
                check=False,
            )

        precisa_cultura, _ = _avaliar_cultura_mensal(agora.strftime("%Y-%m"))
        if precisa_cultura:
            coletar_cultura(executar_beeper=True)

    print("[InsumosAgente] Coleta mecânica concluída (zero API key externa usada).", flush=True)
    return 0


if __name__ == "__main__":
    if "--coletar-cultura" in sys.argv:
        raise SystemExit(coletar_cultura(executar_beeper=True))
    if "--coletar-rss" in sys.argv:
        raise SystemExit(coletar(somente_rss=True))
    if "--coletar" in sys.argv:
        raise SystemExit(coletar(somente_rss=False))
    raise SystemExit(checar_status())
