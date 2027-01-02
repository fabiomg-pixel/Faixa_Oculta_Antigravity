#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gera `data/offline_manifest.json` para o APK Android offline do Faixa Oculta + Leitor.

Politica de retencao padrao:
- Shell do Faixa Oculta (`index.html`, icones, `data/boot.json`, `data/arquivo_index.json`, `data/agenda.json`)
- Boletins diarios + audios MP3 + Jornais (PDFs privados): ultimos 3 dias de calendario
- Semana vigente (com Revistas essenciais e seus PDFs privados): edicao mais recente
- Cultura mensal vigente (Musica, Cinema, Livros): edicao mais recente de cada eixo
- Capas referenciadas por esses JSONs (inclusive Melhores do Ano)
- O APK busca no site publicado, e guarda, as capas que ficarem fora daqui
- App Leitor estatico (`index.html`, `vendor/pdf.min.js`, `vendor/pdf.worker.min.js`)

O site Web ignora este arquivo; o APK usa os hashes SHA-1 para baixar apenas o que mudou.
"""

import hashlib
import json
import os
import re
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT_PATH = os.path.join(ROOT, "data", "offline_manifest.json")
CAPA_RE = re.compile(r"capas/[a-f0-9]{32}\.jpg")
DATA_ISO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

DIAS_RETENCAO = 3
FAIXA_BASE_URL = "https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/"
LEITOR_BASE_URL = "https://fabiomg-pixel.github.io/leitor/"
LEITOR_FILES = [
    "index.html",
    "vendor/pdf.min.js",
    "vendor/pdf.worker.min.js",
]


def _sha1_short(path, categoria):
    # Capas ja tem MD5 de 32 hex no proprio nome do arquivo (content-addressed).
    # Para audios/arquivos grandes, evita leitura integral desnecessaria no Google Drive.
    st = os.stat(path)
    if categoria == "capa":
        m = re.search(r"([a-f0-9]{32})\.jpg$", path)
        if m:
            return m.group(1)[:16]
    if categoria == "audio" or st.st_size > 2 * 1024 * 1024:
        return hashlib.sha1(f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8")).hexdigest()[:16]
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def _add_file(files_map, rel_path, categoria):
    rel_path = rel_path.lstrip("/").replace("\\", "/")
    abs_path = os.path.join(ROOT, rel_path)
    if not os.path.isfile(abs_path):
        return False
    files_map[rel_path] = {
        "path": rel_path,
        "categoria": categoria,
        "bytes": os.path.getsize(abs_path),
        "sha1": _sha1_short(abs_path, categoria),
    }
    return True


def _extract_capas(obj, capas_set):
    txt = json.dumps(obj, ensure_ascii=False)
    for m in CAPA_RE.findall(txt):
        capas_set.add(m)


def _add_pdf_privado(pdfs_map, item, origem):
    if not isinstance(item, dict):
        return
    priv = item.get("pdf_privado")
    if not isinstance(priv, dict):
        return
    path = str(priv.get("path") or "").strip().lstrip("/")
    if not path:
        return
    repo = str(priv.get("repo") or "fabiomg-pixel/faixa-oculta-estado").strip()
    ref = str(priv.get("ref") or "pdfs").strip()
    titulo = str(item.get("revista") or item.get("jornal") or os.path.basename(path)).strip()
    data = str(priv.get("data") or "").strip()[:10]
    key = f"{repo}|{ref}|{path}"
    pdfs_map[key] = {
        "repo": repo,
        "ref": ref,
        "path": path,
        "data": data,
        "titulo": titulo,
        "origem": origem,
    }


def _selecionar_dias_recentes(dias_index, limite_datas=DIAS_RETENCAO):
    datas_vistas = []
    selecionados = []
    for entry in dias_index:
        did = str(entry.get("id") or "").strip()
        if not did:
            continue
        m = DATA_ISO_RE.match(did)
        data_iso = m.group(1) if m else did
        if data_iso not in datas_vistas:
            if len(datas_vistas) >= limite_datas:
                continue
            datas_vistas.append(data_iso)
        selecionados.append(did)
    return selecionados, datas_vistas


def gerar_manifesto(dias_retencao=DIAS_RETENCAO):
    boot_path = os.path.join(ROOT, "data", "boot.json")
    if not os.path.isfile(boot_path):
        raise FileNotFoundError("data/boot.json nao encontrado")

    with open(boot_path, "r", encoding="utf-8") as f:
        boot = json.load(f)

    files_map = {}
    capas_set = set()
    pdfs_map = {}

    # 1. Shell do app Faixa Oculta
    for rel in [
        "index.html",
        "icone.svg",
        "icone-180.png",
        "icone-512.png",
        "data/boot.json",
        "data/arquivo_index.json",
        "data/agenda.json",
        "data/diario.json",
        "data/melhores_2026.json",
    ]:
        _add_file(files_map, rel, "shell")

    _extract_capas(boot, capas_set)

    # Melhores do Ano: o JSON ja entra no shell, entao as capas dele (banner e cartoes) tambem.
    melhores_path = os.path.join(ROOT, "data", "melhores_2026.json")
    if os.path.isfile(melhores_path):
        with open(melhores_path, "r", encoding="utf-8") as f:
            _extract_capas(json.load(f), capas_set)

    # 2. Boletins diarios recentes (ultimos N dias de calendario) + audios + jornais PDF
    dias_index = boot.get("dias_index") or []
    dias_ids, datas_incluidas = _selecionar_dias_recentes(dias_index, dias_retencao)

    for did in dias_ids:
        rel_dia = f"data/dias/{did}.json"
        if not _add_file(files_map, rel_dia, "boletim"):
            continue
        with open(os.path.join(ROOT, rel_dia), "r", encoding="utf-8") as f:
            dia = json.load(f)
        _extract_capas(dia, capas_set)

        audio_rel = str(dia.get("audio") or "").strip().lstrip("/")
        if audio_rel:
            _add_file(files_map, audio_rel, "audio")

        jornais = dia.get("jornais") or {}
        if isinstance(jornais, dict):
            for m in jornais.get("manchetes") or []:
                _add_pdf_privado(pdfs_map, m, f"jornal:{did}")

    # 3. Semana vigente (inclui Revistas essenciais + PDFs privados)
    semanas_index = boot.get("semanas_index") or []
    semana_id = None
    if semanas_index:
        sem_entry = semanas_index[0]
        semana_id = sem_entry.get("id")
        sem_rel = sem_entry.get("shard") or f"data/semanas/{semana_id}.json"
        if _add_file(files_map, sem_rel, "semana"):
            with open(os.path.join(ROOT, sem_rel), "r", encoding="utf-8") as f:
                sem = json.load(f)
            _extract_capas(sem, capas_set)
            revistas = sem.get("revistas") or {}
            if isinstance(revistas, dict):
                for pub in revistas.get("publicacoes") or []:
                    _add_pdf_privado(pdfs_map, pub, "revista")

    # 4. Cultura mensal vigente (Musica, Cinema, Livros)
    edicoes_index = boot.get("edicoes_index") or {}
    cultura_incluida = {}
    for eixo in ["musica", "cinema", "livros"]:
        lista = edicoes_index.get(eixo) or []
        if not lista:
            continue
        atual = lista[0]
        ed_id = atual.get("id")
        ed_rel = atual.get("shard") or f"data/cultura/{eixo}_{ed_id}.json"
        if _add_file(files_map, ed_rel, "cultura"):
            cultura_incluida[eixo] = ed_id
            with open(os.path.join(ROOT, ed_rel), "r", encoding="utf-8") as f:
                cult = json.load(f)
            _extract_capas(cult, capas_set)

    # 5. Capas referenciadas por boot + agenda + dias recentes + semana + cultura
    agenda_path = os.path.join(ROOT, "data", "agenda.json")
    if os.path.isfile(agenda_path):
        with open(agenda_path, "r", encoding="utf-8") as f:
            _extract_capas(json.load(f), capas_set)

    for capa_rel in sorted(capas_set):
        _add_file(files_map, capa_rel, "capa")

    files_list = sorted(files_map.values(), key=lambda x: (x["categoria"], x["path"]))
    pdfs_list = sorted(pdfs_map.values(), key=lambda x: (x["origem"], x["titulo"]))

    totais_por_cat = {}
    for item in files_list:
        c = item["categoria"]
        totais_por_cat[c] = totais_por_cat.get(c, 0) + item["bytes"]

    manifest = {
        "versao": 1,
        "gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "versao_dados": boot.get("versao_dados") or boot.get("hoje_id"),
        "base_url": FAIXA_BASE_URL,
        "leitor_base_url": LEITOR_BASE_URL,
        "retencao_dias": dias_retencao,
        "datas_incluidas": datas_incluidas,
        "dias_ids": dias_ids,
        "semana_id": semana_id,
        "cultura_ids": cultura_incluida,
        "total_arquivos": len(files_list),
        "total_bytes": sum(x["bytes"] for x in files_list),
        "bytes_por_categoria": totais_por_cat,
        "arquivos": files_list,
        "leitor_arquivos": LEITOR_FILES,
        "pdfs_privados": pdfs_list,
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))

    return manifest


if __name__ == "__main__":
    m = gerar_manifesto()
    mb = m["total_bytes"] / (1024 * 1024)
    print(f"OK: {OUT_PATH} ({m['total_arquivos']} arquivos, {mb:.1f} MB total, {len(m['pdfs_privados'])} PDFs privados)")
    print(f"    Datas: {m['datas_incluidas']} | Semana: {m['semana_id']} | Cultura: {m['cultura_ids']}")
    for cat, b in sorted(m["bytes_por_categoria"].items()):
        print(f"    - {cat}: {b / (1024 * 1024):.2f} MB")
    for p in m["pdfs_privados"]:
        print(f"    - PDF [{p['origem']}] {p['titulo']} -> {p['path']}")
