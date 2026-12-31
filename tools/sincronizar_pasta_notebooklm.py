#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/sincronizar_pasta_notebooklm.py
-------------------------------------
Mantém uma pasta plana auxiliar `Meu Drive/Faixa Oculta PDFs/Para NotebookLM/`
com cópias dos:
  - Jornais da semana (`[Jornal] <Nome - Data>.pdf`)
  - Revistas do mês (`[Revista] <Nome - Data>.pdf`)

As subpastas originais (`Jornais/<data>/`, `Revistas/<data>/`, `Recortes/<data>/`)
permanecem 100% intactas (somente leitura).

Regra de segurança:
  - Só envia para a Lixeira (nunca exclui permanentemente) os arquivos antigos de
    um tipo (`[Jornal]` ou `[Revista]`) quando houver pelo menos 1 PDF novo
    encontrado para o período-alvo — evitando deixar a pasta vazia na virada do
    mês ou de uma semana ainda sem edições.

Uso:
    python3 tools/sincronizar_pasta_notebooklm.py                 # sincroniza ambos via gdrive CLI
    python3 tools/sincronizar_pasta_notebooklm.py --so-jornais    # troca semanal (últimos 7 dias ou semana atual)
    python3 tools/sincronizar_pasta_notebooklm.py --so-revistas   # troca mensal (mês atual)
    python3 tools/sincronizar_pasta_notebooklm.py --ultimos-dias 7
    python3 tools/sincronizar_pasta_notebooklm.py --modo local    # no macOS com Google Drive Desktop
    python3 tools/sincronizar_pasta_notebooklm.py --dry-run
"""

import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

PASTA_RAIZ_ID = "1GQ-LCouUoi_P7P4dk5f4YJinIJS3wfZN"       # Meu Drive/Faixa Oculta PDFs
PASTA_JORNAIS_ID = "1Bg9OndFodDVqtw11QscTdfnmkL5Ds7Ty"    # Faixa Oculta PDFs/Jornais
PASTA_REVISTAS_ID = "1CdprcVnBgTc8xffIYHlqFDPQE2lM8Q4Q"   # Faixa Oculta PDFs/Revistas
NOME_DESTINO = "Para NotebookLM"
PREFIXO_JORNAL = "[Jornal] "
PREFIXO_REVISTA = "[Revista] "
LIMITE_NOTEBOOKLM_BYTES = 200 * 1024 * 1024               # 200 MB por fonte
BRT = datetime.timezone(datetime.timedelta(hours=-3))


def _hoje_brt():
    return datetime.datetime.now(BRT).date()


def _encontrar_drive_local():
    env_dir = os.environ.get("FAIXA_PDF_ARCHIVE_DIR")
    if env_dir:
        return os.path.normpath(env_dir)
    cands = sorted(glob.glob(os.path.expanduser("~/Library/CloudStorage/GoogleDrive-*/Meu Drive/Faixa Oculta PDFs")))
    if cands:
        return cands[0]
    return os.path.expanduser("~/Library/CloudStorage/GoogleDrive-fabiomg@biof.ufrj.br/Meu Drive/Faixa Oculta PDFs")


def _gdrive(args, tentativas=4, espera_base=2.0):
    """Executa CLI `gdrive` com pausa leve e retry em caso de rateLimitExceeded."""
    cmd = ["gdrive"] + list(args)
    for tent in range(1, tentativas + 1):
        time.sleep(0.35)
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        err = (r.stderr or r.stdout or "").strip()
        if ("RATE_LIMIT_EXCEEDED" in err or "rateLimitExceeded" in err or "403" in err or "429" in err) and tent < tentativas:
            pausa = espera_base * (2 ** (tent - 1))
            print(f"  [retry {tent}/{tentativas}] limite temporário da API do Drive, aguardando {pausa:.0f}s...")
            time.sleep(pausa)
            continue
        raise RuntimeError(f"Falha em {' '.join(cmd)}: {err[:400]}")
    raise RuntimeError(f"Falha após {tentativas} tentativas: {' '.join(cmd)}")


def _g_ls(folder_id):
    out = _gdrive(["readonly", "ls", folder_id, "--max", "0", "--json"])
    txt = out.strip()
    return json.loads(txt) if txt else []


def _garantir_pasta_destino_gdrive(nome=NOME_DESTINO):
    itens = _g_ls(PASTA_RAIZ_ID)
    for x in itens:
        if x.get("name") == nome and "folder" in str(x.get("mimeType") or ""):
            return x["id"]
    out = _gdrive(["mutate", "mkdir", nome, "--parent", PASTA_RAIZ_ID])
    # Extrai ID da saída do gdrive mkdir ou relê a pasta raiz
    m = re.search(r"([A-Za-z0-9_-]{25,})", out)
    if m:
        return m.group(1)
    for x in _g_ls(PASTA_RAIZ_ID):
        if x.get("name") == nome and "folder" in str(x.get("mimeType") or ""):
            return x["id"]
    raise RuntimeError(f"Não foi possível obter ID da pasta criada '{nome}'. Saída: {out}")


def _datas_alvo_jornais(args):
    hoje = _hoje_brt()
    if args.ultimos_dias and args.ultimos_dias > 0:
        inicio = hoje - datetime.timedelta(days=args.ultimos_dias - 1)
    elif args.semana_inicio:
        inicio = datetime.date.fromisoformat(args.semana_inicio)
    else:
        # Segunda-feira da semana corrente
        inicio = hoje - datetime.timedelta(days=hoje.weekday())
    fim = hoje
    return inicio.isoformat(), fim.isoformat()


def _mes_alvo_revistas(args):
    if args.mes:
        return args.mes
    return _hoje_brt().strftime("%Y-%m")


def _coletar_origens_gdrive(folder_id, pred_data):
    """Retorna lista de dicts {id, name, size, data} de PDFs cujas subpastas YYYY-MM-DD satisfazem pred_data."""
    pastas = sorted(
        [x for x in _g_ls(folder_id) if "folder" in str(x.get("mimeType") or "") and re.match(r"^\d{4}-\d{2}-\d{2}$", x.get("name", ""))],
        key=lambda x: x["name"],
    )
    selecionados = []
    for p in pastas:
        d = p["name"]
        if not pred_data(d):
            continue
        for f in _g_ls(p["id"]):
            if f.get("mimeType") == "application/pdf":
                selecionados.append({
                    "id": f["id"],
                    "name": f["name"],
                    "size": int(f.get("size") or 0),
                    "data": d,
                })
    return selecionados


def _sincronizar_grupo_gdrive(dest_id, prefixo, rotulo, origens, atuais_por_nome, dry_run=False):
    print(f"\n=== {rotulo} ({len(origens)} PDFs encontrados no período) ===")
    if not origens:
        print(f"  [AVISO] Nenhum PDF encontrado para {rotulo}. Mantendo arquivos atuais intactos.")
        return {"copiados": 0, "mantidos": len([n for n in atuais_por_nome if n.startswith(prefixo)]), "removidos": 0, "grandes": []}

    alvo_nomes = {prefixo + o["name"]: o for o in origens}
    atuais_grupo = {n: it for n, it in atuais_por_nome.items() if n.startswith(prefixo)}
    remover = [(n, it) for n, it in atuais_grupo.items() if n not in alvo_nomes]
    copiar = [(n, o) for n, o in sorted(alvo_nomes.items()) if n not in atuais_grupo]
    mantidos = len(atuais_grupo) - len(remover)
    grandes = []

    for n, o in sorted(alvo_nomes.items()):
        if o["size"] > LIMITE_NOTEBOOKLM_BYTES:
            grandes.append((n, o["size"] / (1024 * 1024)))

    if dry_run:
        print(f"  [dry-run] manter={mantidos}, copiar={len(copiar)}, remover(lixeira)={len(remover)}")
        for n, _ in copiar[:10]:
            print(f"    + {n}")
        for n, _ in remover[:10]:
            print(f"    - {n}")
        return {"copiados": len(copiar), "mantidos": mantidos, "removidos": len(remover), "grandes": grandes}

    for n, o in copiar:
        print(f"  + copiando {n} ({o['size'] / 1048576:.1f} MB)")
        out = _gdrive(["mutate", "cp", o["id"], n, "--parent", dest_id])
        _ = out

    for n, it in remover:
        print(f"  - movendo para lixeira: {n}")
        _gdrive(["mutate", "trash", it["id"]])

    return {"copiados": len(copiar), "mantidos": mantidos, "removidos": len(remover), "grandes": grandes}


def _sincronizar_gdrive(args):
    dest_id = _garantir_pasta_destino_gdrive()
    print(f"Pasta destino no Drive: {NOME_DESTINO} (ID: {dest_id})")
    print(f"URL: https://drive.google.com/drive/folders/{dest_id}")

    atuais = _g_ls(dest_id)
    atuais_por_nome = {x["name"]: x for x in atuais if x.get("mimeType") == "application/pdf"}
    fazer_jornais = not args.so_revistas
    fazer_revistas = not args.so_jornais
    resumo = {}

    if fazer_jornais:
        d_ini, d_fim = _datas_alvo_jornais(args)
        orig_j = _coletar_origens_gdrive(PASTA_JORNAIS_ID, lambda d: d_ini <= d <= d_fim)
        resumo["jornais"] = _sincronizar_grupo_gdrive(
            dest_id, PREFIXO_JORNAL, f"Jornais ({d_ini} a {d_fim})", orig_j, atuais_por_nome, dry_run=args.dry_run
        )

    if fazer_revistas:
        mes = _mes_alvo_revistas(args)
        orig_r = _coletar_origens_gdrive(PASTA_REVISTAS_ID, lambda d: d.startswith(mes + "-"))
        resumo["revistas"] = _sincronizar_grupo_gdrive(
            dest_id, PREFIXO_REVISTA, f"Revistas ({mes})", orig_r, atuais_por_nome, dry_run=args.dry_run
        )

    print("\n=== RESUMO FINAL ===")
    grandes_tot = []
    for k, v in resumo.items():
        print(f"  {k}: mantidos={v['mantidos']}, copiados={v['copiados']}, removidos={v['removidos']}")
        grandes_tot.extend(v["grandes"])
    if grandes_tot:
        print("\n[ATENÇÃO] Arquivos acima do limite de 200 MB por fonte do NotebookLM:")
        for nome, mb in grandes_tot:
            print(f"  - {nome}: {mb:.1f} MB")


def _sincronizar_local(args):
    base = _encontrar_drive_local()
    if not os.path.isdir(base):
        sys.exit(f"Pasta local do Google Drive não encontrada: {base}")
    dest = os.path.join(base, NOME_DESTINO)
    os.makedirs(dest, exist_ok=True)
    fazer_jornais = not args.so_revistas
    fazer_revistas = not args.so_jornais

    def _sync(sub, prefixo, pred, rotulo):
        origem_root = os.path.join(base, sub)
        if not os.path.isdir(origem_root):
            print(f"[AVISO] Pasta não encontrada: {origem_root}")
            return
        encontrados = []
        for d in sorted(os.listdir(origem_root)):
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d) or not pred(d):
                continue
            pdir = os.path.join(origem_root, d)
            if not os.path.isdir(pdir):
                continue
            for fn in sorted(os.listdir(pdir)):
                if fn.lower().endswith(".pdf"):
                    encontrados.append((prefixo + fn, os.path.join(pdir, fn)))
        print(f"\n=== {rotulo} ({len(encontrados)} PDFs) ===")
        if not encontrados:
            print("  [AVISO] Nenhum PDF novo encontrado; mantendo os atuais.")
            return
        alvo = {n for n, _ in encontrados}
        for fn in os.listdir(dest):
            if fn.startswith(prefixo) and fn not in alvo:
                if args.dry_run:
                    print(f"  [dry-run] - {fn}")
                else:
                    os.remove(os.path.join(dest, fn))
        for n, src in encontrados:
            dst = os.path.join(dest, n)
            if not os.path.exists(dst):
                if args.dry_run:
                    print(f"  [dry-run] + {n}")
                else:
                    shutil.copy2(src, dst)
                    print(f"  + {n}")

    if fazer_jornais:
        d_ini, d_fim = _datas_alvo_jornais(args)
        _sync("Jornais", PREFIXO_JORNAL, lambda d: d_ini <= d <= d_fim, f"Jornais ({d_ini} a {d_fim})")
    if fazer_revistas:
        mes = _mes_alvo_revistas(args)
        _sync("Revistas", PREFIXO_REVISTA, lambda d: d.startswith(mes + "-"), f"Revistas ({mes})")


def main():
    ap = argparse.ArgumentParser(description="Sincroniza pasta plana 'Para NotebookLM' no Google Drive")
    ap.add_argument("--modo", choices=["gdrive", "local"], default="gdrive")
    ap.add_argument("--so-jornais", action="store_true", help="Atualiza apenas [Jornal] (rotação semanal)")
    ap.add_argument("--so-revistas", action="store_true", help="Atualiza apenas [Revista] (rotação mensal)")
    ap.add_argument("--semana-inicio", default=None, help="Data inicial YYYY-MM-DD para jornais")
    ap.add_argument("--ultimos-dias", type=int, default=0, help="Usa janela móvel dos últimos N dias para jornais")
    ap.add_argument("--mes", default=None, help="Mês alvo YYYY-MM para revistas")
    ap.add_argument("--dry-run", action="store_true", help="Apenas mostra o que seria copiado/removido")
    args = ap.parse_args()

    if args.modo == "local":
        _sincronizar_local(args)
    else:
        _sincronizar_gdrive(args)


if __name__ == "__main__":
    main()
