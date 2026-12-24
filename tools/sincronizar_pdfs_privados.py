#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sincroniza os PDFs privados atuais (Jornais e Revistas arquivados no Meu Drive) para a
branch `pdfs` do repositório PRIVADO `fabiomg-pixel/faixa-oculta-estado`, e vincula
`pdf_privado` (+ `pagina_pdf` em todas as reportagens/colunistas) em `data/revista.json`.

Dessa forma:
- ZERO arquivos `.pdf` entram no repositório público (`Faixa_Oculta_Antigravity`).
- A branch `main` de `faixa-oculta-estado` (`estado.json`) permanece intocada (< 50 KB).
- A branch `pdfs` mantém apenas o recorte rolante dos PDFs vigentes (~<= 85 MB/arquivo,
  otimizados sem perda de leitura caso passem de 85 MB), sem acumular histórico no Git.
- O app `Leitor` (https://fabiomg-pixel.github.io/leitor/) baixa o PDF real autenticado
  pelo token `fo-sync-token` direto para a estante (IndexedDB) e abre na página pedida.
"""

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_PRIVADO_URL = "https://github.com/fabiomg-pixel/faixa-oculta-estado.git"
REPO_PRIVADO_SLUG = "fabiomg-pixel/faixa-oculta-estado"
BRANCH_PDFS = "pdfs"
MAX_FILE_BYTES = 23 * 1024 * 1024   # Alvo para evitar timeout HTTP 408 no push
HARD_MAX_BYTES = 85 * 1024 * 1024   # Folga abaixo do teto de 100 MB do GitHub
BATCH_MAX_BYTES = 20 * 1024 * 1024  # Limite por push para evitar timeout HTTP 408/502
CACHE_OPT_DIR = os.path.join(tempfile.gettempdir(), "fo_pdf_opt_cache")


def _encontrar_drive_base():
    env_dir = os.environ.get("FAIXA_PDF_ARCHIVE_DIR")
    if env_dir:
        return os.path.normpath(env_dir)
    cands = sorted(glob.glob(os.path.expanduser("~/Library/CloudStorage/GoogleDrive-*/Meu Drive/Faixa Oculta PDFs")))
    if cands:
        return cands[0]
    return os.path.expanduser("~/Library/CloudStorage/GoogleDrive-fabiomg@biof.ufrj.br/Meu Drive/Faixa Oculta PDFs")


PDF_ARCHIVE_DIR = _encontrar_drive_base()


def _slug(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:56] or "edicao"


def _localizar_pdf(veiculo, data_iso, perfil="diario"):
    from datetime import datetime, timedelta
    pasta_tipo = "Revistas" if perfil == "semana" else "Jornais"
    nome_safe = re.sub(r'[\\/:*?"<>|]+', "-", str(veiculo)).strip()
    datas = []
    if data_iso and re.match(r"^\d{4}-\d{2}-\d{2}$", str(data_iso)[:10]):
        base_dt = datetime.strptime(str(data_iso)[:10], "%Y-%m-%d").date()
        janela = range(0, -14, -1) if perfil == "semana" else [0, -1, 1, -2, -3]
        for off in janela:
            datas.append((base_dt + timedelta(days=off)).strftime("%Y-%m-%d"))
    for dt_s in datas:
        cand = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, dt_s, f"{nome_safe} - {dt_s}.pdf")
        if os.path.exists(cand) and os.path.getsize(cand) > 10240:
            return cand, dt_s
    # Fallback pelo arquivo mais recente do veículo apenas para revistas semanais/mensais
    if perfil == "semana":
        padrao = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, "*", f"{nome_safe} - *.pdf")
        achados = sorted(glob.glob(padrao), reverse=True)
        for cand in achados:
            if os.path.getsize(cand) > 10240:
                dt_dir = os.path.basename(os.path.dirname(cand))
                return cand, dt_dir
    return None, None


def _rasterizar_pdf_limitado(src_pdf, dest_pdf, target_max_px, jpg_q):
    doc_src = fitz.open(src_pdf)
    doc_out = fitz.open()
    for p in doc_src:
        w, h = float(p.rect.width or 600.0), float(p.rect.height or 800.0)
        maior = max(1.0, w, h)
        scale = min(2.0, float(target_max_px) / maior)
        pix = p.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        img_bytes = pix.tobytes("jpeg", jpg_quality=jpg_q)
        norm_ratio = min(1.0, 900.0 / maior)
        pg_new = doc_out.new_page(width=w * norm_ratio, height=h * norm_ratio)
        pg_new.insert_image(pg_new.rect, stream=img_bytes)
    doc_out.save(dest_pdf, garbage=4, deflate=True)
    doc_out.close()
    doc_src.close()
    return os.path.getsize(dest_pdf)


def _copiar_ou_comprimir_pdf(src_pdf, dest_pdf):
    os.makedirs(os.path.dirname(dest_pdf), exist_ok=True)
    sz = os.path.getsize(src_pdf)
    if sz <= MAX_FILE_BYTES or fitz is None:
        shutil.copy2(src_pdf, dest_pdf)
        return os.path.getsize(dest_pdf)

    os.makedirs(CACHE_OPT_DIR, exist_ok=True)
    cache_key = hashlib.md5(f"{src_pdf}|{sz}|{int(os.path.getmtime(src_pdf))}".encode("utf-8")).hexdigest()
    cache_pdf = os.path.join(CACHE_OPT_DIR, f"{cache_key}.pdf")
    if os.path.exists(cache_pdf) and 10240 < os.path.getsize(cache_pdf) <= MAX_FILE_BYTES:
        shutil.copy2(cache_pdf, dest_pdf)
        return os.path.getsize(dest_pdf)

    # Estágio A: recompressão inline em subprocesso isolado (protege contra SIGBUS do PyMuPDF/MuPDF)
    print(f"  [Compactar PDF] {os.path.basename(src_pdf)} ({sz/1e6:.1f} MB > {MAX_FILE_BYTES/1e6:.0f} MB)...")
    n_pages = 0
    novo_sz = sz + 1
    local_in = os.path.join(CACHE_OPT_DIR, f"_tmp_{cache_key}.pdf")
    try:
        shutil.copy2(src_pdf, local_in)
        src_work = local_in
    except Exception:
        src_work = src_pdf
    try:
        code_a = (
            "import fitz, sys; "
            "d = fitz.open(sys.argv[1]); "
            "print(len(d)); "
            "d.rewrite_images(dpi_threshold=115, dpi_target=96, quality=68); "
            "d.save(sys.argv[2], garbage=4, deflate=True); "
            "d.close()"
        )
        res_a = subprocess.run(
            [sys.executable, "-c", code_a, src_work, dest_pdf],
            capture_output=True, text=True, timeout=120
        )
        if res_a.returncode == 0 and os.path.exists(dest_pdf):
            linhas = [ln.strip() for ln in (res_a.stdout or "").splitlines() if ln.strip().isdigit()]
            if linhas:
                n_pages = int(linhas[0])
            novo_sz = os.path.getsize(dest_pdf)
        else:
            print(f"    Aviso Estágio A ({os.path.basename(src_pdf)}): rc={res_a.returncode} — usando fallback seguro.")
    except Exception as e:
        print(f"    Aviso Estágio A ({os.path.basename(src_pdf)}): {e}")

    # Estágio B: rasterização progressiva até caber abaixo de MAX_FILE_BYTES
    if novo_sz > MAX_FILE_BYTES:
        try:
            if n_pages <= 0:
                doc_tmp = fitz.open(src_work)
                n_pages = len(doc_tmp)
                doc_tmp.close()
            tiers = [
                (1350.0 if n_pages > 100 else 1550.0, 68 if n_pages > 100 else 72),
                (1100.0, 52),
                (960.0, 44),
                (820.0, 38),
            ]
            for target_px, jpg_q in tiers:
                novo_sz = _rasterizar_pdf_limitado(src_work, dest_pdf, target_px, jpg_q)
                if novo_sz <= MAX_FILE_BYTES:
                    break
        except Exception as e:
            print(f"    Aviso Estágio B ({os.path.basename(src_pdf)}): {e}")

    if os.path.exists(local_in):
        try:
            os.remove(local_in)
        except Exception:
            pass

    if novo_sz > sz and sz <= HARD_MAX_BYTES:
        shutil.copy2(src_pdf, dest_pdf)
        novo_sz = sz

    if novo_sz <= HARD_MAX_BYTES:
        shutil.copy2(dest_pdf, cache_pdf)
    print(f"    -> Otimizado para {novo_sz/1e6:.1f} MB.")
    return novo_sz


def _garantir_paginas_reportagens(item, pdf_path, total_pages=None):
    """Preenche `pagina_pdf` (1-based) em reportagens e colunistas usando recortar_paginas_pdf."""
    if not fitz or not pdf_path or not os.path.exists(pdf_path):
        return
    try:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import recortar_paginas_pdf
        doc = fitz.open(pdf_path)
        n_pags = len(doc)
        if not item.get("total_paginas"):
            item["total_paginas"] = n_pags
        textos = [recortar_paginas_pdf._norm(doc[i].get_text("text")[:3500]) for i in range(n_pags)]
        for sub in list(item.get("reportagens") or []) + list(item.get("colunistas") or []):
            if not isinstance(sub, dict):
                continue
            p_fis = sub.get("pagina_pdf")
            if isinstance(p_fis, int) and 1 <= p_fis <= n_pags:
                continue
            p_res = recortar_paginas_pdf._resolver_pagina_fisica(
                doc, textos, sub.get("pagina"),
                titulo=sub.get("titulo", ""), autor=sub.get("autor", "")
            )
            if p_res and 1 <= p_res <= n_pags:
                sub["pagina_pdf"] = int(p_res)
        doc.close()
    except Exception as e:
        print(f"  [Aviso paginas] {item.get('jornal') or item.get('revista')}: {e}")


def main():
    rev_path = os.path.join(ROOT, "data", "revista.json")
    with open(rev_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    dias = db.get("dias", {})
    semanas = db.get("semanas", {})

    # Coletar PDFs das 4 edições diárias mais recentes + semana mais recente
    dias_alvo = sorted(dias.keys())[-4:]
    sems_alvo = sorted(semanas.keys())[-1:]

    arquivos_sync = {}  # repo_rel_path -> src_local_path
    vinculados_j = 0
    vinculados_r = 0

    for dk in dias_alvo:
        j = dias[dk].get("jornais")
        if not isinstance(j, dict):
            continue
        dt_ed = j.get("data_edicao") or dk[:10]
        for m in j.get("manchetes") or []:
            nome = m.get("jornal") or ""
            if not nome:
                continue
            metodo = str(m.get("metodo_extracao") or "").lower()
            if "rss" in metodo:
                m.pop("pdf_privado", None)
                m.pop("url_pdf", None)
                continue
            src, dt_real = _localizar_pdf(nome, dt_ed, perfil="diario")
            if not src:
                m.pop("pdf_privado", None)
                continue
            dt_slug = dt_real or dt_ed
            rel_repo = f"jornais/{dt_slug}/{_slug(nome)}.pdf"
            arquivos_sync[rel_repo] = src
            _garantir_paginas_reportagens(m, src)
            m["pdf_privado"] = {
                "repo": REPO_PRIVADO_SLUG,
                "ref": BRANCH_PDFS,
                "path": rel_repo,
                "data": dt_slug,
            }
            vinculados_j += 1

    for sk in sems_alvo:
        revs = semanas[sk].get("revistas")
        if not isinstance(revs, dict):
            continue
        dt_ed = revs.get("data_edicao") or sk
        for p in revs.get("publicacoes") or []:
            nome = p.get("revista") or p.get("jornal") or ""
            if not nome:
                continue
            # Para mensais/bimestrais sem edição de dezembro em Drive, evita vincular PDF de mês anterior se título já for de dez/2026
            src, dt_real = _localizar_pdf(nome, dt_ed, perfil="semana")
            if not src:
                continue
            # Só vincula PDF de edição se for recente (>= 2026-11-14) para mensais antigas não confundirem edição
            if dt_real and dt_real < "2026-11-10":
                continue
            dt_slug = dt_real or dt_ed
            rel_repo = f"revistas/{dt_slug}/{_slug(nome)}.pdf"
            arquivos_sync[rel_repo] = src
            _garantir_paginas_reportagens(p, src)
            p["pdf_privado"] = {
                "repo": REPO_PRIVADO_SLUG,
                "ref": BRANCH_PDFS,
                "path": rel_repo,
                "data": dt_slug,
            }
            vinculados_r += 1

    print(f"[SyncPDFsPrivados] Arquivos únicos a publicar na branch '{BRANCH_PDFS}': {len(arquivos_sync)} "
          f"({vinculados_j} entradas jornais, {vinculados_r} entradas revistas).")

    if not arquivos_sync:
        print("Nenhum PDF encontrado para sincronizar.")
        return

    with tempfile.TemporaryDirectory(prefix="fo_pdfs_sync_") as tmp_dir:
        repo_dir = os.path.join(tmp_dir, "repo")
        os.makedirs(repo_dir, exist_ok=True)
        subprocess.run(["git", "init", "-b", BRANCH_PDFS], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "config", "user.name", "Faixa Oculta Bot"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "faixa-oculta@users.noreply.github.com"], cwd=repo_dir, check=True)
        # Configurar limites de memória e buffer para push HTTP
        subprocess.run(["git", "config", "http.postBuffer", "524288000"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "http.version", "HTTP/1.1"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "pack.windowMemory", "256m"], cwd=repo_dir, check=True)
        subprocess.run(["git", "remote", "add", "origin", REPO_PRIVADO_URL], cwd=repo_dir, check=True)

        total_bytes = 0
        manifest = {}
        staged_sizes = []
        for rel_repo, src in sorted(arquivos_sync.items()):
            dest = os.path.join(repo_dir, rel_repo)
            sz = _copiar_ou_comprimir_pdf(src, dest)
            total_bytes += sz
            manifest[rel_repo] = {"bytes": sz}
            staged_sizes.append((rel_repo, sz))

        with open(os.path.join(repo_dir, "manifest.json"), "w", encoding="utf-8") as mf:
            json.dump({"arquivos": manifest}, mf, ensure_ascii=False, indent=2)

        print(f"[SyncPDFsPrivados] Volume total do snapshot na branch '{BRANCH_PDFS}': {total_bytes/1e6:.1f} MB.")

        # Agrupar em lotes <= 65 MB por push para evitar timeout/HTTP 502 no GitHub
        batches = []
        cur_files = []
        cur_bytes = 0
        for rel_repo, sz in staged_sizes:
            if cur_files and cur_bytes + sz > BATCH_MAX_BYTES:
                batches.append(cur_files)
                cur_files = [rel_repo]
                cur_bytes = sz
            else:
                cur_files.append(rel_repo)
                cur_bytes += sz
        if cur_files:
            batches.append(cur_files)
        if not batches:
            batches.append(["manifest.json"])
        else:
            batches[-1].append("manifest.json")

        n_batches = len(batches)
        print(f"[SyncPDFsPrivados] Enviando snapshot em {n_batches} lotes para {REPO_PRIVADO_SLUG} (branch {BRANCH_PDFS})...")
        import time
        for i, batch_files in enumerate(batches, start=1):
            batch_sz = sum(manifest.get(p, {}).get("bytes", 0) for p in batch_files)
            print(f"  -> Lote {i}/{n_batches} ({len(batch_files)} arquivos, {batch_sz/1e6:.1f} MB)...")
            subprocess.run(["git", "add", "--"] + batch_files, cwd=repo_dir, check=True)
            subprocess.run(["git", "commit", "-m", f"Snapshot PDFs vigentes (lote {i}/{n_batches})"], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL)
            push_cmd = ["git", "push"] + (["--force"] if i == 1 else []) + ["origin", f"{BRANCH_PDFS}:{BRANCH_PDFS}"]
            esperas = [5, 15, 30, 45, 60]
            for tentativa in range(1, 7):
                try:
                    subprocess.run(push_cmd, cwd=repo_dir, check=True)
                    break
                except subprocess.CalledProcessError:
                    if tentativa >= 6:
                        raise
                    wait_s = esperas[min(tentativa - 1, len(esperas) - 1)]
                    print(f"     Aviso no push do lote {i}/{n_batches} (tentativa {tentativa}/6); aguardando {wait_s}s...", flush=True)
                    time.sleep(wait_s)

    # Salvar revista.json atualizado com `pdf_privado` e `pagina_pdf`
    with open(rev_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    print("[SyncPDFsPrivados] Concluído com sucesso e gravado em data/revista.json!")


if __name__ == "__main__":
    main()
