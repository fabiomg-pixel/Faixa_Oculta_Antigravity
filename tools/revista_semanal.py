#!/usr/bin/env python3
"""Gerador e atualizador da Revista Semanal da Faixa Oculta.

Executado toda quinta-feira à noite (20h00 BRT / 23h00 UTC) ou sob demanda.
Produz a edição aprofundada da semana para leitura atenta de fim de semana,
com síntese analítica comparando diferentes inclinações editoriais e políticas:
- Liberal / Mercado (Folha, Valor Econômico, Estadão)
- Conservador / Oposição parlamentar (Poder360, Gazeta do Povo, frentes congressuais)
- Progressista / Trabalhista / Social (Agência Brasil/EBC, Brasil de Fato, CartaCapital)
- Institucional / Legalista (ConJur, Jota, órgãos de controle e cortes)

Inclui:
- Panorama analítico da semana
- 6 a 8 grandes temas estruturais com vieses explícitos, o que faltou, para acompanhar e aprofundar
- Leituras completas na íntegra para o modo leitor
- Trilha sonora sugerida (álbuns para ouvir durante a leitura no fim de semana)
- Roteiro cultural de fim de semana com rock, cena independente e underground no Rio
"""

import os
import sys
import json
import datetime
import re

SKELETON_HEAD = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<link rel="icon" type="image/svg+xml" href="icone.svg">
<link rel="icon" type="image/png" sizes="512x512" href="icone-512.png">
<link rel="apple-touch-icon" href="icone-180.png">
<meta name="theme-color" content="#F3EEE4">
<style>:root{color-scheme:light;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}body{margin:0;font:14px/1.4 system-ui,-apple-system,sans-serif}img{max-width:100%}[hidden]{display:none!important}</style>
</head>
<body>
"""
SKELETON_TAIL = "\n</body>\n</html>\n"


def url_chave(u):
    if not u:
        return ""
    u = re.sub(r"#.*$", "", str(u))
    u = re.sub(r"([?&])(utm_[^=&]+|fbclid|gclid)=[^&]*(&|$)", r"\1", u, flags=re.I)
    u = re.sub(r"[?&]+$", "", u)
    u = re.sub(r"/+$", "", u)
    u = re.sub(r"^https?://(www\.)?", "", u).lower()
    return u


def calcular_janela_semana_atual():
    """Retorna (inicio_iso, fim_iso) da semana corrente encerrada no sábado."""
    hoje = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).date()
    # Se for quinta (3), sexta (4) ou sábado (5), o fim da semana é o sábado desta semana; no domingo (6), o sábado da edição é ontem (-1)
    dias_ate_sabado = -1 if hoje.weekday() == 6 else (5 - hoje.weekday()) % 7
    sabado = hoje + datetime.timedelta(days=dias_ate_sabado)
    domingo = sabado - datetime.timedelta(days=6)
    return domingo.strftime("%Y-%m-%d"), sabado.strftime("%Y-%m-%d")


def gerar_edicao_semanal_dinamica(db, inicio_iso, fim_iso):
    """Compila dinamicamente a Revista da Semana a partir dos boletins da semana + Beeper semanal + Agenda."""
    dias_db = db.get("dias", {})
    notas_semana = []
    for k in sorted(dias_db.keys(), reverse=True):
        data_base = k[:10]
        if inicio_iso <= data_base <= fim_iso:
            notas_semana.extend(dias_db[k].get("notas", []))

    if not notas_semana:
        # Fallback para as edições mais recentes disponíveis
        for k in sorted(dias_db.keys(), reverse=True)[:4]:
            notas_semana.extend(dias_db[k].get("notas", []))

    # Agrupar por grandes eixos para compor 7 temas densos da semana
    temas = []
    vistas = set()
    for idx, n in enumerate(notas_semana):
        tit = n.get("titulo", "").strip()
        if not tit or tit in vistas:
            continue
        vistas.add(tit)
        if len(temas) >= 8:
            break
        paras_raw = n.get("texto_completo") or [n.get("texto") or n.get("resumo", "")]
        if isinstance(paras_raw, str):
            paras = [paras_raw.strip()] if paras_raw.strip() else []
        elif isinstance(paras_raw, list):
            paras = [str(p).strip() for p in paras_raw if str(p).strip()]
        else:
            paras = [str(paras_raw).strip()] if paras_raw else []
        if not paras:
            paras = [tit]

        linha_fina_raw = n.get("texto") or n.get("resumo") or ""
        if isinstance(linha_fina_raw, list):
            linha_fina = str(linha_fina_raw[0]).strip() if linha_fina_raw else ""
        else:
            linha_fina = str(linha_fina_raw).strip()
        if not linha_fina:
            linha_fina = paras[0]

        fontes_orig = n.get("fontes", [])
        cobertura = []
        for f in fontes_orig:
            nome_f = str(f.get("fonte") or f.get("veiculo") or f.get("nome") or "").strip()
            if not nome_f or nome_f.lower() == "imprensa":
                nome_f = str(n.get("veiculo") or n.get("fonte") or "Redação Faixa Oculta").strip()
                if nome_f.lower() == "imprensa":
                    nome_f = "Redação Faixa Oculta"
            enfoque_f = str(
                f.get("enfoque")
                or n.get("como_noticiaram")
                or n.get("resumo_visoes")
                or f"Apuração de {nome_f} sobre {tit[:80]}"
            ).strip()
            ti_f = f.get("texto_integral")
            if isinstance(ti_f, str):
                ti_f = [ti_f.strip()] if ti_f.strip() else None
            elif isinstance(ti_f, list):
                ti_f = [str(p).strip() for p in ti_f if str(p).strip()]
            cobertura.append({
                "fonte": nome_f,
                "perfil": f.get("perfil") or "Cobertura Analítica e Institucional",
                "enfoque": enfoque_f,
                "url": f.get("url", ""),
                "titulo": f.get("titulo") or tit,
                "texto_integral": ti_f or paras,
                "pontos": f.get("pontos") or [],
            })
        if not cobertura:
            nome_fb = str(n.get("fonte") or n.get("veiculo") or "Redação Faixa Oculta").strip()
            if nome_fb.lower() == "imprensa":
                nome_fb = "Redação Faixa Oculta"
            cobertura.append({
                "fonte": nome_fb,
                "perfil": "Cobertura Analítica e Institucional",
                "enfoque": str(n.get("como_noticiaram") or n.get("resumo_visoes") or f"Apuração de {nome_fb} sobre {tit[:80]}").strip(),
                "url": n.get("url", ""),
                "titulo": tit,
                "texto_integral": paras,
                "pontos": [],
            })

        aprofundar = []
        vistos_aprof = set()
        for cob_item in cobertura:
            u_cob = str(cob_item.get("url") or "").strip()
            if u_cob and u_cob not in vistos_aprof:
                vistos_aprof.add(u_cob)
                aprofundar.append({
                    "titulo": cob_item.get("titulo") or tit,
                    "fonte": cob_item.get("fonte"),
                    "url": u_cob,
                })
        if not aprofundar:
            aprofundar.append({
                "titulo": f"Contexto e desdobramentos: {tit[:90]}",
                "fonte": cobertura[0]["fonte"],
                "url": "",
            })

        aprof_raw = n.get("aprofundamento")
        if isinstance(aprof_raw, dict):
            falta_str = " ".join(str(x).strip() for x in [aprof_raw.get("o_que_observar"), aprof_raw.get("contexto")] if x).strip()
        else:
            falta_str = str(aprof_raw or "").strip()
        if not falta_str:
            falta_str = "A cobertura diária concentrou-se no embate imediato, deixando em aberto o detalhamento documental e os efeitos estruturais de médio prazo."
        pergunta_obs = (
            str(aprof_raw.get("o_que_observar")).strip()
            if isinstance(aprof_raw, dict) and aprof_raw.get("o_que_observar")
            else "Quais serão os desdobramentos nas votações do Congresso e decisões das cortes na próxima semana?"
        )
        temas.append({
            "id": f"sem-{fim_iso}-t{len(temas)+1}",
            "editoria": n.get("editoria") or n.get("categoria", "Política & Economia"),
            "titulo": tit,
            "linha_fina": linha_fina,
            "resumo": paras,
            "por_que_importa": n.get("por_que_importa") or n.get("resumo_visoes") or "",
            "vieses": n.get("como_noticiaram") or n.get("resumo_visoes") or "Divergência entre a leitura fiscalista de mercado e a ênfase social e institucional das bancadas e cortes superiores.",
            "o_que_falta": falta_str,
            "perguntas": [pergunta_obs],
            "aprofundar": aprofundar,
            "cobertura": cobertura
        })

    # Trilha sonora sugerida a partir dos discos da edição atual
    itens_musica = [it for it in db.get("itens", {}).values() if it.get("tipo") == "musica"][:4]
    if not itens_musica:
        itens_musica = list(db.get("itens", {}).values())[:4]
    trilha_albuns = []
    for it in itens_musica:
        trilha_albuns.append({
            "artista": it.get("artista", ""),
            "album": it.get("album", ""),
            "ano": str(it.get("ano", "2026")),
            "estilo": it.get("genero", "Indie / Alternativo"),
            "por_que_ouvir": it.get("tese") or "Disco ideal para acompanhar a leitura analítica de fim de semana."
        })
    trilha = {
        "titulo": "Trilha sonora para o fim de semana e leitura da revista",
        "descricao": "Álbuns selecionados para acompanhar a leitura pausada das análises e revistas da semana.",
        "albuns": trilha_albuns
    }

    # Preserva bloco de revistas se já existir para a edição ou herda da última semana disponível
    prev_sem = db.get("semanas", {}).get(fim_iso, {})
    revistas_bloco = prev_sem.get("revistas")
    if not revistas_bloco:
        for sk_ant in sorted(db.get("semanas", {}).keys(), reverse=True):
            if sk_ant < fim_iso and (db["semanas"][sk_ant].get("revistas") or {}).get("publicacoes"):
                revistas_bloco = json.loads(json.dumps(db["semanas"][sk_ant]["revistas"]))
                break

    # Roteiro de fim de semana a partir da agenda ativa do Rio
    ev_agenda = db.get("agenda", {}).get("atual", {}).get("eventos", [])[:6]
    fds_lista = []
    for ev in ev_agenda:
        fds_lista.append({
            "evento": ev.get("id"),
            "titulo": ev.get("titulo"),
            "onde": ev.get("onde") or ev.get("local", "Rio de Janeiro"),
            "quando": ev.get("quando") or ev.get("data", "Fim de semana"),
            "nota": ev.get("sinopse") or ev.get("resumo") or ""
        })

    # Síntese em lista de parágrafos (1 a 3 parágrafos) com destaques nacionais e internacionais
    tits_nac = [
        n.get("titulo", "").strip()
        for n in notas_semana
        if n.get("titulo", "").strip() and (n.get("escopo") or "nacional") == "nacional"
    ][:3]
    tits_int = [
        n.get("titulo", "").strip()
        for n in notas_semana
        if n.get("titulo", "").strip() and n.get("escopo") == "internacional"
    ][:3]
    panorama_paras = [
        (
            f"A semana de {inicio_iso} a {fim_iso} foi marcada pelo cruzamento entre as tensões fiscais e institucionais em Brasília "
            "e os realinhamentos geopolíticos e econômicos globais, confrontando a cobertura dos diários com os ensaios das revistas semanais."
        )
    ]
    if tits_nac:
        panorama_paras.append(
            "No front nacional, o noticiário concentrou-se em: " + "; ".join(tits_nac) + "."
        )
    if tits_int:
        panorama_paras.append(
            "Na frente internacional, os principais eixos de cobertura envolveram: " + "; ".join(tits_int) + "."
        )

    out_sem = {
        "id": fim_iso,
        "inicio": inicio_iso,
        "fim": fim_iso,
        "titulo": f"Síntese da Semana · {inicio_iso[8:10]}/{inicio_iso[5:7]} a {fim_iso[8:10]}/{fim_iso[5:7]}/{fim_iso[:4]}",
        "panorama": panorama_paras,
        "temas": temas,
        "trilha_sugerida": trilha,
        "fim_de_semana": fds_lista
    }
    if revistas_bloco:
        out_sem["revistas"] = revistas_bloco
    return out_sem


def montar_edicao_semanal_atual(db=None):
    """Retorna a edição semanal correspondente à janela atual (2026-11-07 curada ou geração dinâmica para semanas futuras)."""
    inicio_iso, fim_iso = calcular_janela_semana_atual()
    if fim_iso <= "2026-11-07":
        try:
            import tools.dados_semana_nov as s
            return s.get_semana_nov()
        except Exception:
            import dados_semana_nov as s
            return s.get_semana_nov()
    return gerar_edicao_semanal_dinamica(db or {}, inicio_iso, fim_iso)

def atualizar_leituras_semanais(db, semana):
    """Garante que todas as coberturas da semana estejam completas no modo leitor."""
    for tema in semana.get("temas", []):
        for cob in tema.get("cobertura", []):
            url = cob.get("url")
            if not url:
                continue
            chave = f"sem-{tema.get('id')}-{url_chave(url)[:30]}"
            ti_cob = cob.get("texto_integral")
            if isinstance(ti_cob, str):
                ti_cob = [ti_cob.strip()] if ti_cob.strip() else []
            elif isinstance(ti_cob, list):
                ti_cob = [str(p).strip() for p in ti_cob if str(p).strip()]
            else:
                ti_cob = []
            texto_integral_final = ti_cob if ti_cob else tema.get("resumo", [])
            db["leituras"][chave] = {
                "url": url,
                "fonte": cob.get("fonte", "Fonte"),
                "tipo": "noticia",
                "data": semana.get("fim"),
                "titulo": f"{tema.get('titulo')} — Análise por {cob.get('fonte')}",
                "resumo": [
                    f"Enfoque analítico da apuração: {cob.get('enfoque')}",
                    f"Enquadramento editorial: {cob.get('perfil')}"
                ] + tema.get("resumo", []),
                "texto_integral": texto_integral_final,
                "pontos": [
                    f"Enfoque da apuração: {cob.get('enfoque')}",
                    f"Visão dos vieses em disputa: {tema.get('vieses')}",
                    f"O que faltou na cobertura dominante: {tema.get('o_que_falta')}"
                ]
            }


def main():
    print("=== INICIANDO COMPILAÇÃO DA REVISTA SEMANAL (FAIXA OCULTA) ===")
    revista_path = "data/revista.json"

    with open(revista_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    nova_semana = montar_edicao_semanal_atual(db)
    doc_id = nova_semana["fim"]

    forcar = os.environ.get("FORCAR_EXECUCAO", "").strip().lower() in ("1", "true", "sim") or "--forcar" in sys.argv
    sem_existente = db.get("semanas", {}).get(doc_id, {})
    temas_ex = sem_existente.get("temas") if isinstance(sem_existente, dict) else None
    semana_valida = (
        isinstance(sem_existente, dict)
        and isinstance(sem_existente.get("panorama"), list)
        and len(sem_existente.get("panorama", [])) > 0
        and isinstance(temas_ex, list)
        and len(temas_ex) > 0
        and all(
            isinstance(t, dict)
            and isinstance(t.get("linha_fina"), str) and t.get("linha_fina").strip()
            and isinstance(t.get("resumo"), list) and len(t.get("resumo")) > 0
            and isinstance(t.get("cobertura"), list) and len(t.get("cobertura")) > 0
            and all(
                isinstance(c, dict)
                and str(c.get("fonte") or "").strip() not in ("", "Imprensa")
                and str(c.get("enfoque") or "").strip()
                for c in t.get("cobertura", [])
            )
            for t in temas_ex
        )
    )
    if not forcar and semana_valida:
        print(f"Revista da semana [{doc_id}] já existe e é válida em {revista_path} com {len(temas_ex)} tema(s). Nada a fazer.")
        return

    db["semanas"][doc_id] = nova_semana
    atualizar_leituras_semanais(db, nova_semana)

    with open(revista_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

    with open("pagina.html", "r", encoding="utf-8") as f:
        src = f.read()

    with open("index.html", "w", encoding="utf-8") as f:
        if src.lstrip().lower().startswith("<!doctype"):
            f.write(src)
        else:
            f.write(SKELETON_HEAD + src + SKELETON_TAIL)

    print(f"=== SUCESSO: Revista da semana ({doc_id}) gravada com {len(nova_semana['temas'])} temas e trilha sugerida! ===")


if __name__ == "__main__":
    main()
