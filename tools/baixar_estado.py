#!/usr/bin/env python3
"""Baixa as marcações pessoais da Faixa Oculta para a curadoria.

O site (GitHub Pages) grava 👍/👎/✓, comentários, idas, notas de gosto e notícias salvas em
estado.json no repositório PRIVADO fabiomg-pixel/faixa-oculta-estado. Este script usa o `gh`
já autenticado no Mac para baixar esse arquivo e escreve:

  data/estado_leitor.json   o documento inteiro, no formato que tools/sync_radar.py aceita em --estado
  data/perfil_gosto.json    resumo para a curadoria: o que foi curtido, descartado e aproveitado por eixo

Os dois arquivos são pessoais e estão no .gitignore: o repositório do site é público.

Uso:
  python3 tools/baixar_estado.py            # baixa e mostra o resumo
  python3 tools/sync_radar.py --radar DIR --estado data/estado_leitor.json --saida DIR
"""
import base64
import json
import os
import subprocess
import sys
from collections import Counter

REPO = "fabiomg-pixel/faixa-oculta-estado"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SAIDA_ESTADO = os.path.join(ROOT, "data", "estado_leitor.json")
SAIDA_PERFIL = os.path.join(ROOT, "data", "perfil_gosto.json")

# Valores de marca usados pela página (botões de afinidade e da agenda).
# Valores gravados pelos botões: obras usam quero (👍 Sim) / nao (👎 Não) / ouvi (✓ já aproveitado);
# a agenda usa quero / nao / talvez / fui / naofui.
POSITIVAS = {"quero", "talvez"}
NEGATIVAS = {"nao", "naofui"}
APROVEITADAS = {"ouvi", "fui"}


def baixar():
    for gh in ("gh", "/opt/homebrew/bin/gh", "/usr/local/bin/gh"):
        try:
            r = subprocess.run(
                [gh, "api", "-H", "Accept: application/vnd.github.raw", f"repos/{REPO}/contents/estado.json"],
                capture_output=True, text=True, timeout=60
            )
        except FileNotFoundError:
            continue
        if r.returncode != 0:
            sys.exit(f"Falha ao ler {REPO}: {r.stderr.strip()}")
        data = json.loads(r.stdout or "{}")
        if isinstance(data, dict) and "data" in data and "version" in data:
            return data["data"] or {}
        return data
    sys.exit("gh não encontrado; instale o GitHub CLI e rode `gh auth login`.")


COLECOES = {"itens": "musica", "cine_itens": "cinema", "livro_itens": "livros", "cultura": "cultura", "semanas": "semana", "dias": "boletim"}


def catalogo():
    """id da obra -> (eixo, ficha curta) a partir de data/revista.json."""
    try:
        with open(os.path.join(ROOT, "data", "revista.json"), encoding="utf-8") as f:
            db = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for col, eixo in COLECOES.items():
        for iid, it in (db.get(col) or {}).items():
            if isinstance(it, dict):
                out[iid] = (eixo, {k: it[k] for k in ("titulo", "album", "artista", "autor", "genero", "ano", "edicao") if it.get(k)})
    return out


def resumir(est):
    marcas = est.get("marcas") or {}
    cat = catalogo()
    por_eixo = {}
    for chave, valor in marcas.items():
        v = str(valor).lower()
        grupo = "curtidas" if v in POSITIVAS else "descartadas" if v in NEGATIVAS else "aproveitadas" if v in APROVEITADAS else "outras"
        if chave.startswith("radar:"):
            eixo, ficha = "agenda", {"evento": chave[len("radar:"):]}
        else:
            eixo, ficha = cat.get(chave, ("outros", {}))
        por_eixo.setdefault(eixo, {}).setdefault(grupo, []).append({"id": chave, "marca": v, **ficha})
    return {
        "atualizado": est.get("atualizado", ""),
        "totais": dict(Counter(str(v).lower() for v in marcas.values())),
        "por_eixo": por_eixo,
        "comentarios": est.get("comentarios") or {},
        "notas_de_gosto": est.get("notas_novas") or [],
        "pedidos_eventos": est.get("pedidos_eventos") or [],
        "diario_mod": len(est.get("diario_mod") or {}),
        "importacoes_diario": est.get("importacoes_diario") or [],
        "importacoes_pendentes": sum(1 for p in (est.get("importacoes_diario") or []) if isinstance(p, dict) and str(p.get("estado") or "pendente") == "pendente"),
        "noticias_salvas": [
            {"chave": k, "titulo": (n.get("nota") or {}).get("titulo", ""), "boletim": n.get("data_boletim", "")}
            for k, n in (est.get("noticias_salvas") or {}).items() if isinstance(n, dict)
        ],
    }


def main():
    est = baixar()
    os.makedirs(os.path.dirname(SAIDA_ESTADO), exist_ok=True)
    with open(SAIDA_ESTADO, "w", encoding="utf-8") as f:
        json.dump(est, f, ensure_ascii=False, indent=1)
    perfil = resumir(est)
    with open(SAIDA_PERFIL, "w", encoding="utf-8") as f:
        json.dump(perfil, f, ensure_ascii=False, indent=1)
    print(f"Estado de {perfil['atualizado'] or 'sem data'}: {sum(perfil['totais'].values())} marcações {perfil['totais']}")
    for e, grupos in sorted(perfil["por_eixo"].items()):
        print(f"  {e:10s} " + " · ".join(f"{g} {len(v)}" for g, v in grupos.items()))
    print(f"  comentários {len(perfil['comentarios'])} · notas de gosto {len(perfil['notas_de_gosto'])} · pedidos de eventos {len(perfil['pedidos_eventos'])} · memórias {perfil['diario_mod']} · importações {len(perfil['importacoes_diario'])} ({perfil['importacoes_pendentes']} pendentes) · notícias salvas {len(perfil['noticias_salvas'])}")
    print(f"Gravado: {os.path.relpath(SAIDA_ESTADO, ROOT)} e {os.path.relpath(SAIDA_PERFIL, ROOT)}")


if __name__ == "__main__":
    main()
