#!/usr/bin/env python3
"""Preenche `url_pdf` (botão "📄 Abrir PDF ↗") em todos os jornais e revistas que têm PDF arquivado no Drive.

O processamento do Beeper só grava `url_pdf` na edição do dia; edições anteriores ficavam sem botão mesmo com o PDF
guardado em `Meu Drive/Faixa Oculta PDFs/{Jornais,Revistas}/<data>/<Veículo> - <data>.pdf`. Esta etapa roda dentro de
`tools/particionar_dados_v2.py` (só nos dados que vão para o site; `data/revista.json` não é regravado) e também pode
ser chamada à mão para conferir a cobertura:

  python3 tools/preencher_url_pdf.py          # relatório: quantos jornais/revistas ganhariam o botão

O link é privado (`drive.google.com/file/d/<id>/view`): abre para a conta Google dona do Drive. Os PDFs nunca vão
para o repositório público.
"""
import os
import re
import subprocess
from datetime import date, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# A pasta do projeto fica em Meu Drive/Antigravity/Radar Cultural; o arquivo de PDFs, em Meu Drive/Faixa Oculta PDFs.
ARQUIVO = os.environ.get("FAIXA_PDF_ARCHIVE_DIR") or os.path.join(os.path.dirname(os.path.dirname(ROOT)), "Faixa Oculta PDFs")

_cache_id = {}
_cache_pasta = {}


def _drive_id(caminho):
    if caminho in _cache_id:
        return _cache_id[caminho]
    fid = None
    try:
        out = subprocess.run(["xattr", "-p", "com.google.drivefs.item-id#S", caminho], capture_output=True, text=True, timeout=4).stdout.strip()
        if re.match(r"^[A-Za-z0-9_\-]{15,}$", out):
            fid = out
    except Exception:
        pass
    _cache_id[caminho] = fid
    return fid


def _chave(nome):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r'[\\/:*?"<>|]+', "-", str(nome)).lower())


def _pdfs_da_data(tipo, dia):
    """{chave do veículo: caminho} dos PDFs de uma pasta de data."""
    pasta = os.path.join(ARQUIVO, tipo, dia)
    if pasta not in _cache_pasta:
        achados = {}
        if os.path.isdir(pasta):
            for fn in os.listdir(pasta):
                m = re.match(r"^(.*) - \d{4}-\d{2}-\d{2}\.pdf$", fn)
                if m:
                    achados[_chave(m.group(1))] = os.path.join(pasta, fn)
        _cache_pasta[pasta] = achados
    return _cache_pasta[pasta]


def url_pdf(tipo, veiculo, datas):
    k = _chave(veiculo)
    if not k:
        return None
    for d in datas:
        cam = _pdfs_da_data(tipo, d)
        alvo = cam.get(k) or next((p for kk, p in cam.items() if kk.startswith(k) or k.startswith(kk)), None)
        if alvo:
            fid = _drive_id(alvo)
            if fid:
                return f"https://drive.google.com/file/d/{fid}/view"
    return None


def _datas(base, offsets):
    try:
        b = date.fromisoformat(str(base)[:10])
    except ValueError:
        return []
    return [(b + timedelta(days=o)).isoformat() for o in offsets]


def preencher(db):
    """Completa url_pdf em db['dias'][*].jornais.manchetes e db['semanas'][*].revistas.publicacoes. Devolve contagens."""
    if not os.path.isdir(ARQUIVO):
        return {"arquivo_ausente": ARQUIVO}
    st = {"jornais": 0, "jornais_preenchidos": 0, "revistas": 0, "revistas_preenchidas": 0}
    for dia in (db.get("dias") or {}).values():
        jor = (dia or {}).get("jornais") or {}
        base = jor.get("data_edicao") or dia.get("data")
        for m in jor.get("manchetes") or []:
            st["jornais"] += 1
            if not m.get("url_pdf"):
                u = url_pdf("Jornais", m.get("jornal") or m.get("revista"), _datas(base, [0, -1, 1]))
                if u:
                    m["url_pdf"] = u
                    st["jornais_preenchidos"] += 1
    for sem in (db.get("semanas") or {}).values():
        pubs = ((sem or {}).get("revistas") or {}).get("publicacoes") or []
        fim = sem.get("fim") or sem.get("id")
        for p in pubs:
            st["revistas"] += 1
            if not p.get("url_pdf"):
                u = url_pdf("Revistas", p.get("revista") or p.get("jornal"), _datas(p.get("data_edicao") or fim, range(2, -12, -1)))
                if u:
                    p["url_pdf"] = u
                    st["revistas_preenchidas"] += 1
    return st


if __name__ == "__main__":
    import json

    db = json.load(open(os.path.join(ROOT, "data", "revista.json"), encoding="utf-8"))
    antes = sum(1 for d in db.get("dias", {}).values() for m in ((d or {}).get("jornais") or {}).get("manchetes") or [] if m.get("url_pdf"))
    st = preencher(db)
    print(f"Arquivo de PDFs: {ARQUIVO}")
    print(f"Jornais com botão antes: {antes} · preenchidos agora: {st.get('jornais_preenchidos')} de {st.get('jornais')}")
    print(f"Revistas preenchidas agora: {st.get('revistas_preenchidas')} de {st.get('revistas')}")
