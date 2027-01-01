#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/ponte_radar.py
--------------------
Ponte bidirecional entre o Radar Cultural (agenda/diário/locais) e a Faixa Oculta.

Roda em todo boletim da noite (e na rotina das segundas e quintas com `--coletar`):
1. Baixa o estado mais recente do leitor via `tools/baixar_estado.py` (se `gh` disponível).
2. Sincroniza marcações (`radar:*`), comentários, notas de gosto e idas (`idas_mod`/`idas_del`),
   preservando integralmente `fotos` anexadas às idas.
3. Processa pedidos de "Mandar um evento" (`pedidos_eventos` com `estado == "pedido"`):
   lê a URL e cria o cartão na agenda, SEM marcar "quero" nem registrar ida no lugar do leitor.
4. Atualiza `agenda.locais` com coordenadas conhecidas do Rio e geocodifica novos locais das idas
   via Nominatim OpenStreetMap.
5. Normaliza cartões ("um cartão por evento e local") e, quando `--coletar` é passado,
   varre as fontes expandidas do Radar Cultural do Rio (`tools/radar_agenda_rio.py`).
"""

import argparse
import datetime
import json
import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    from tools import baixar_estado
    from tools import radar_agenda_rio as radar
except ImportError:
    import baixar_estado
    import radar_agenda_rio as radar

REVISTA_PATH = os.path.join(ROOT_DIR, "data", "revista.json")
ESTADO_PATH = os.path.join(ROOT_DIR, "data", "estado_leitor.json")
DECISOES = {"quero", "talvez", "fui", "nao", "naofui"}


def carregar_estado(baixar_remoto=True):
    if baixar_remoto:
        try:
            est = baixar_estado.baixar()
            if isinstance(est, dict):
                os.makedirs(os.path.dirname(ESTADO_PATH), exist_ok=True)
                with open(ESTADO_PATH, "w", encoding="utf-8") as f:
                    json.dump(est, f, ensure_ascii=False, indent=1)
                return est
        except SystemExit as e:
            print(f"[Ponte] Aviso ao baixar estado remoto: {e}")
        except Exception as e:
            print(f"[Ponte] Aviso ao baixar estado remoto: {e}")

    if os.path.exists(ESTADO_PATH):
        try:
            with open(ESTADO_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "data" in data and "version" in data:
                data = data["data"]
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def sincronizar_estado_para_agenda(db, est):
    ag = db.setdefault("agenda", {})
    atual = ag.setdefault("atual", {})
    retorno = atual.setdefault("retorno", {})
    idas_list = atual.setdefault("idas", [])
    notas_list = atual.setdefault("notas", [])
    pedidos_list = atual.setdefault("pedidos", [])

    marcas = est.get("marcas") or {}
    marcas_em = est.get("marcas_em") or {}
    comentarios = est.get("comentarios") or {}

    ret_atualizados = 0
    for chave, valor in marcas.items():
        if not str(chave).startswith("radar:") or valor not in DECISOES:
            continue
        rid = str(chave)[len("radar:"):]
        em = str(marcas_em.get(chave) or "")
        cur = retorno.get(rid) or {}
        if cur.get("decisao") == valor:
            continue
        if cur.get("em") and em and str(cur["em"]) > em:
            continue
        retorno[rid] = {**cur, "decisao": valor, "em": em or cur.get("em", ""), "origem": "faixa-oculta"}
        ret_atualizados += 1

    # Tratar desmarcações explícitas (chave removida de `marcas`, mas carimbada em `marcas_em`)
    for chave, em in marcas_em.items():
        if not str(chave).startswith("radar:") or chave in marcas:
            continue
        rid = str(chave)[len("radar:"):]
        cur = retorno.get(rid) or {}
        if cur.get("decisao") and em and str(em) > str(cur.get("em") or ""):
            novo_cur = {k: v for k, v in cur.items() if k != "decisao"}
            novo_cur["em"] = str(em)
            novo_cur["origem"] = "faixa-oculta"
            retorno[rid] = novo_cur
            ret_atualizados += 1

    for rid, c in comentarios.items():
        if not isinstance(c, dict):
            continue
        texto = str(c.get("texto") or "").strip()
        em = str(c.get("em") or "")
        cur = retorno.get(rid) or {}
        if texto == cur.get("nota", ""):
            continue
        nota_em_atual = str(cur.get("nota_em") or cur.get("em") or "")
        if nota_em_atual and em and nota_em_atual > em:
            continue
        retorno[rid] = {**cur, "nota": texto, "nota_em": em or nota_em_atual, "origem": "faixa-oculta"}
        ret_atualizados += 1

    # Idas (preservando fotos anexadas e respeitando timestamps de exclusão)
    idas_por_id = {str(i.get("id")): dict(i) for i in idas_list if isinstance(i, dict) and i.get("id")}
    idas_del = est.get("idas_del") or {}
    for did, del_em in idas_del.items():
        did_s = str(did)
        cur_ida = idas_por_id.get(did_s)
        if cur_ida and str(cur_ida.get("atualizadoEm") or "") > str(del_em or ""):
            continue
        idas_por_id.pop(did_s, None)

    idas_sinc = 0
    for iid, ida in (est.get("idas_mod") or {}).items():
        if not isinstance(ida, dict) or not ida.get("titulo") or not ida.get("data"):
            continue
        del_em = str(idas_del.get(iid) or "")
        if del_em and del_em >= str(ida.get("atualizadoEm") or ""):
            continue
        atual_ida = idas_por_id.get(iid)
        if atual_ida and str(atual_ida.get("atualizadoEm") or "") > str(ida.get("atualizadoEm") or ""):
            fotos_a = list(atual_ida.get("fotos") or [])
            for f_item in (ida.get("fotos") or []):
                if f_item not in fotos_a:
                    fotos_a.append(f_item)
            if fotos_a:
                atual_ida["fotos"] = fotos_a
            continue
        nova_ida = {**ida, "id": iid}
        fotos_merged = list(atual_ida.get("fotos") or []) if atual_ida else []
        for f_item in (nova_ida.get("fotos") or []):
            if f_item not in fotos_merged:
                fotos_merged.append(f_item)
        if fotos_merged:
            nova_ida["fotos"] = fotos_merged
        idas_por_id[iid] = nova_ida
        idas_sinc += 1

    atual["idas"] = sorted(
        idas_por_id.values(),
        key=lambda x: f"{x.get('data','')}{x.get('hora','')}",
        reverse=True,
    )
    if "fomos" in atual:
        atual["fomos"] = list(atual["idas"])

    # Notas de gosto
    notas_por_id = {str(n.get("id")): dict(n) for n in notas_list if isinstance(n, dict) and n.get("id")}
    for n in (est.get("notas_novas") or []):
        if isinstance(n, dict) and n.get("id") and str(n.get("texto") or "").strip():
            nid = str(n["id"])
            if nid not in notas_por_id:
                notas_por_id[nid] = {"id": nid, "texto": str(n["texto"]).strip(), "em": str(n.get("em") or "")}
    atual["notas"] = sorted(notas_por_id.values(), key=lambda x: str(x.get("em") or ""), reverse=True)

    # Pedidos de eventos ("Mandar um evento")
    pedidos_por_id = {str(p.get("id")): dict(p) for p in pedidos_list if isinstance(p, dict) and p.get("id")}
    for p in (est.get("pedidos_eventos") or []):
        if isinstance(p, dict) and p.get("id") and p.get("url"):
            pid = str(p["id"])
            if pid not in pedidos_por_id:
                pedidos_por_id[pid] = dict(p)

    eventos = atual.setdefault("eventos", [])
    pedidos_proc = 0
    for pid, ped in pedidos_por_id.items():
        if ped.get("estado") != "pedido":
            continue
        ev, info = radar.extrair_evento_de_url(
            ped["url"],
            data_sugerida=ped.get("data_sugerida"),
            comentario=ped.get("comentario"),
        )
        if ev:
            if not any(e.get("id") == ev["id"] for e in eventos):
                eventos.append(ev)
            ped["estado"] = "feito"
            ped["evento_id"] = ev["id"]
            ped["fonte_usada"] = info
            ped["processado_em"] = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="seconds")
            # Nunca marca 'quero' nem cria ida automaticamente no lugar do leitor
            pedidos_proc += 1
        else:
            ped["estado"] = "nao-deu"
            ped["motivo"] = info or "Não foi possível ler os dados da página."
            ped["processado_em"] = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="seconds")

    atual["pedidos"] = sorted(pedidos_por_id.values(), key=lambda x: str(x.get("pedido_em") or ""), reverse=True)[:15]
    return {"retornos": ret_atualizados, "idas": idas_sinc, "pedidos": pedidos_proc}


def main():
    ap = argparse.ArgumentParser(description="Ponte Radar Cultural <-> Faixa Oculta")
    ap.add_argument("--coletar", action="store_true", help="Roda coleta expandida de fontes do Rio além da ponte")
    ap.add_argument("--sem-download", action="store_true", help="Não tenta baixar estado_leitor.json do GitHub")
    ap.add_argument("--sem-nominatim", action="store_true", help="Não consulta Nominatim para geocodificação")
    args = ap.parse_args()

    if not os.path.exists(REVISTA_PATH):
        print(f"[Ponte] Erro: {REVISTA_PATH} não encontrado.")
        sys.exit(1)

    with open(REVISTA_PATH, "r", encoding="utf-8") as f:
        db = json.load(f)

    est = carregar_estado(baixar_remoto=not args.sem_download)

    if args.coletar:
        res_col = radar.coletar_e_atualizar_agenda(db, preservar_existentes=True)
        print(f"[Ponte+Coleta] {res_col}")

    res_sync = sincronizar_estado_para_agenda(db, est)

    if not args.coletar:
        atual = db.setdefault("agenda", {}).setdefault("atual", {})
        retorno = atual.setdefault("retorno", {})
        evs_norm, migrados = radar.normalizar_cartoes_por_evento_e_local(atual.get("eventos", []), retorno=retorno)
        hoje_iso = datetime.date.today().isoformat()
        evs_norm = [
            e for e in evs_norm
            if (not e.get("fim") or str(e.get("fim"))[:10] >= hoje_iso)
            and not radar._eh_evento_comercial_evitar(
                e.get("titulo", ""), e.get("sobre", ""), e.get("local", ""), e.get("fonte", "")
            )
        ]
        atual["eventos"] = evs_norm
        meta_fds = radar.avaliar_meta_fds(evs_norm)
        rod = atual.setdefault("rodada", {})
        rod["meta_fds"] = meta_fds
        rod["ponte_em"] = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="seconds")
        print(f"[Ponte] Normalizados {len(evs_norm)} eventos ({migrados} desmembrados); meta FDS: {meta_fds['encontrados']}/{meta_fds['alvo']}")

    locais, novos_geo = radar.atualizar_coordenadas_locais(
        db,
        extra_idas=(est.get("idas_mod") or {}).values() if isinstance(est.get("idas_mod"), dict) else None,
        consultar_nominatim=not args.sem_nominatim,
    )

    # Processar fila de importações do Diário (música, cinema, livros e eventos)
    res_imp = {"processados": 0, "revisao": 0, "falhas": 0}
    try:
        try:
            from tools import processar_importacoes_diario as imp_diario
        except ImportError:
            import processar_importacoes_diario as imp_diario
        melhores_path = os.path.join(ROOT_DIR, "data", "melhores_2026.json")
        melhores_data = {}
        if os.path.exists(melhores_path):
            with open(melhores_path, "r", encoding="utf-8") as fm:
                melhores_data = json.load(fm)
        res_imp = imp_diario.processar_importacoes(db, est, melhores_data=melhores_data)
    except Exception as e:
        print(f"[Ponte] Aviso ao processar importações do Diário: {e}")

    with open(REVISTA_PATH, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)

    print(
        f"[Ponte] Sincronização concluída: retornos={res_sync['retornos']}, idas={res_sync['idas']}, "
        f"pedidos_feitos={res_sync['pedidos']}, importacoes_ok={res_imp.get('processados', 0)}, "
        f"revisao={res_imp.get('revisao', 0)}, locais={len(locais)} (+{novos_geo} geocodificados)."
    )


if __name__ == "__main__":
    main()
