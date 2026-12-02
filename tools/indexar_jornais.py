#!/usr/bin/env python3
"""Índice de matérias dos jornais e revistas do dia, para ler os PDFs gastando poucos tokens.

Tudo o que é pesado roda aqui, no Mac, sem custo de tokens:
  - texto embutido (PDF vetorial) via PyMuPDF;
  - páginas escaneadas via OCR do Apple Vision, com a página recortada em 6 faixas horizontais de largura inteira
    (o Vision reduz a página inteira antes de ler e corrompe a letra miúda dos jornais; em faixas recupera ~2× o
    texto, e a largura inteira não parte os títulos ao meio);
  - separação em matérias pelo tamanho da letra dos títulos e pela coluna de cada bloco.

Quem escreve o boletim lê só o índice (~4 mil tokens por jornal) e depois abre apenas as matérias escolhidas.

Uso:
  python3 tools/indexar_jornais.py indexar [--data AAAA-MM-DD] [--tipo Jornais|Revistas]
      Processa a pasta "Meu Drive/Faixa Oculta PDFs/<tipo>/<data>/" e imprime o índice (também gravado em indice.md).
  python3 tools/indexar_jornais.py ler --ids FOLHA:12,FOLHA:15,NYT:3 [--data ...] [--max 9000]
      Imprime o texto limpo das matérias escolhidas (no máximo --max caracteres cada).
  python3 tools/indexar_jornais.py paginas --jornal FOLHA --pags 2,3 [--data ...]
      Texto corrido de páginas inteiras (para editorial e opinião quando o índice não separar bem).

O cache fica fora do repositório, em ~/.faixaoculta/jornais/<tipo>/<data>/ (os textos são de uso pessoal:
nunca vão para o site nem para o Git).
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import fitz  # PyMuPDF

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ARQUIVO = os.environ.get("FAIXA_PDF_ARCHIVE_DIR") or os.path.normpath(os.path.join(ROOT, "..", "..", "Faixa Oculta PDFs"))
CACHE = os.path.expanduser("~/.faixaoculta/jornais")
VISION_BIN = os.path.expanduser("~/.faixaoculta/bin/faixa_vision_ocr_v2")
VERSAO = 4

# Códigos curtos e estáveis para os veículos mais comuns; os demais ganham um código derivado do nome.
CODIGOS = {
    "folha de s.paulo": "FOLHA", "o estado de s. paulo": "ESTADAO", "o globo": "GLOBO", "valor econômico": "VALOR",
    "financial times": "FT", "the guardian": "GUARDIAN", "the new york times": "NYT", "the times uk": "TIMES",
    "the washington post": "WAPO", "the wall street journal": "WSJ", "le monde": "LEMONDE", "el país": "ELPAIS",
    "the economist": "ECONOMIST", "the telegraph": "TELEGRAPH", "the independent": "INDEPENDENT",
}
SECOES = re.compile(
    r"^(pol[ií]tica|poder|mercado|economia|neg[oó]cios|finan[çc]as|mundo|internacional|world|business|opini[aã]o|"
    r"opinion|editorial|editoriais|comment|cotidiano|metr[oó]pole|rio|brasil|sa[uú]de|ci[eê]ncia|science|cultura|"
    r"ilustrada|caderno 2|segundo caderno|esporte[s]?|sport|arts|national|nation|u\.s\.|tecnologia|educa[çc][aã]o|"
    r"eu&|empresas|legisla[çc][aã]o|front page|primeira p[aá]gina|news|features|obituaries|letters|cartas)\b",
    re.I,
)


def hoje_sp():
    return datetime.now(timezone(timedelta(hours=-3))).strftime("%Y-%m-%d")


def codigo(veiculo, usados):
    c = CODIGOS.get(veiculo.lower())
    if not c:
        palavras = [p for p in re.findall(r"[A-Za-zÀ-ú]+", veiculo) if p.lower() not in ("the", "o", "a", "de", "do", "da", "s")]
        c = "".join(palavras)[:8].upper() or "PUB"
    base, n = c, 2
    while c in usados:
        c, n = f"{base}{n}", n + 1
    usados.add(c)
    return c


def limpar(t):
    t = t.replace("­", "").replace("ﬁ", "fi").replace("ﬂ", "fl")
    t = re.sub(r"(\w)-\s+([a-zà-ú])", r"\1\2", t)  # hifenização de fim de linha ("contin- ued")
    t = re.sub(r"\b([A-ZÀ-Ú]) ([a-zà-ú]{2,})", r"\1\2", t)  # capitular separada ("B olsonaristas")
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------- extração de linhas com posição e tamanho
def linhas_vetoriais(page):
    """Linhas do texto embutido: (x0, y0, x1, y1, tamanho, texto), em pontos da página."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            txt = "".join(s["text"] for s in spans)
            tam = max(s["size"] for s in spans)
            x0, y0, x1, y1 = ln["bbox"]
            out.append((x0, y0, x1, y1, tam, txt))
    return out


def linhas_ocr(page, tmpdir, cols=1, rows=6, dpi=250):
    """OCR do Apple Vision em 6 faixas com 2% de sobreposição; devolve linhas em pontos da página."""
    r = page.rect
    out, vistos = [], set()
    ov = 0.02
    for i in range(rows):
        for j in range(cols):
            fx0, fy0 = max(0, j / cols - ov), max(0, i / rows - ov)
            fx1, fy1 = min(1, (j + 1) / cols + ov), min(1, (i + 1) / rows + ov)
            clip = fitz.Rect(r.width * fx0, r.height * fy0, r.width * fx1, r.height * fy1)
            img = os.path.join(tmpdir, f"p{page.number}_{i}{j}.png")
            page.get_pixmap(dpi=dpi, clip=clip).save(img)
            try:
                saida = subprocess.run([VISION_BIN, img, "en-US"], capture_output=True, text=True, timeout=120).stdout
            except Exception:
                saida = ""
            finally:
                try:
                    os.remove(img)
                except OSError:
                    pass
            for ln in saida.splitlines():
                partes = ln.split("|", 4)
                if len(partes) < 5 or not partes[4].strip():
                    continue
                y, x, w, h = (int(p) / 1000 for p in partes[:4])
                x0 = clip.x0 + x * clip.width
                y0 = clip.y0 + y * clip.height
                x1, y1 = x0 + w * clip.width, y0 + h * clip.height
                chave = (re.sub(r"\W+", "", partes[4].lower())[:40], round(y0 / 6), round(x0 / 20))
                if chave in vistos:
                    continue
                vistos.add(chave)
                out.append((x0, y0, x1, y1, (y1 - y0) * 0.8, partes[4]))
    return out


# ---------------------------------------------------------------- matérias
def caderno_da_pagina(linhas, altura):
    topo = sorted((l for l in linhas if l[1] < altura * 0.07), key=lambda l: l[1])
    for l in topo:
        t = l[5].strip()
        m = SECOES.match(t)
        if m and len(t) <= 40:
            return m.group(0).strip().title()
    return ""


def materias_da_pagina(linhas, pagina, largura, altura):
    linhas = [l for l in linhas if len(l[5].strip()) > 1]
    if not linhas:
        return []
    corpo = statistics.median(l[4] for l in linhas)
    lim_titulo = corpo * 1.55
    caderno = caderno_da_pagina(linhas, altura)
    ordenadas = sorted(linhas, key=lambda l: (l[1], l[0]))

    # Títulos: linhas grandes, juntando as linhas vizinhas do mesmo título (e a linha fina logo abaixo).
    titulos = []
    for l in ordenadas:
        if l[4] < lim_titulo or len(l[5].strip()) < 4 or l[1] < altura * 0.04:
            continue
        ult = titulos[-1] if titulos else None
        mesma_coluna = min(l[2], ult["x1"]) - max(l[0], ult["x0"]) > -largura * 0.02 if ult else False
        abaixo = ult and mesma_coluna and 0 <= l[1] - ult["y1"] < l[4] * 1.6
        ao_lado = ult and abs(l[1] - ult["y0"]) < l[4] * 0.6 and -largura * 0.01 < l[0] - ult["x1"] < largura * 0.04
        if abaixo or ao_lado:
            ult["texto"] += " " + l[5]
            ult["y1"], ult["x1"], ult["x0"] = max(ult["y1"], l[3]), max(ult["x1"], l[2]), min(ult["x0"], l[0])
        else:
            titulos.append({"x0": l[0], "x1": l[2], "y0": l[1], "y1": l[3], "texto": l[5], "tam": l[4]})
    titulos = [t for t in titulos if len(limpar(t["texto"])) >= 12]

    mats = [{"titulo": limpar(t["texto"]), "pag": pagina, "caderno": caderno, "box": t, "linhas": []} for t in titulos]
    sobra = {"titulo": "", "pag": pagina, "caderno": caderno, "box": None, "linhas": []}
    for l in ordenadas:
        if l[4] >= lim_titulo:
            continue
        cx = (l[0] + l[2]) / 2
        melhor, dist = None, None
        for m in mats:
            b = m["box"]
            if b["y0"] - corpo > l[1]:
                continue  # título abaixo da linha
            if not (b["x0"] - largura * 0.02 <= cx <= max(b["x1"], b["x0"] + largura * 0.12) + largura * 0.02):
                continue  # outra coluna
            d = l[1] - b["y0"]
            if dist is None or d < dist:
                melhor, dist = m, d
        (melhor or sobra)["linhas"].append(l)

    saida = []
    for m in mats + ([sobra] if len(sobra["linhas"]) > 8 else []):
        ls = sorted(m["linhas"], key=lambda l: (round(l[0] / (largura * 0.12)), l[1]))
        texto = limpar(" ".join(l[5] for l in ls))
        if len(texto) < 500:
            continue
        autor = ""
        for l in ls[:6]:
            t = l[5].strip()
            if re.match(r"^(por|by)\s+[A-ZÀ-Ú]", t, re.I) and len(t) < 60:
                autor = re.sub(r"^(por|by)\s+", "", t, flags=re.I).strip()
                break
        saida.append({"pag": pagina, "caderno": m["caderno"], "titulo": m["titulo"] or "(sem título detectado)",
                      "autor": autor, "texto": texto})
    return saida


def processar_pdf(caminho, veiculo):
    doc = fitz.open(caminho)
    mats, n_ocr = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        # O OCR é o gargalo: até 4 páginas em paralelo. PyMuPDF não é thread-safe no mesmo documento, então
        # cada tarefa abre o seu.
        def _isolada(i):
            d2 = fitz.open(caminho)
            p = d2[i]
            linhas = linhas_vetoriais(p)
            usou = sum(len(l[5]) for l in linhas) < 300 and os.path.exists(VISION_BIN)
            if usou:
                linhas = linhas_ocr(p, tmp)
            return i, usou, materias_da_pagina(linhas, i + 1, p.rect.width, p.rect.height)

        with ThreadPoolExecutor(max_workers=4) as pool:
            for i, usou, ms in sorted(pool.map(_isolada, range(len(doc))), key=lambda r: r[0]):
                n_ocr += usou
                mats.extend(ms)
    return {"veiculo": veiculo, "paginas": len(doc), "paginas_ocr": n_ocr, "materias": mats}


# ---------------------------------------------------------------- índice enxuto
OPINIAO = re.compile(r"opini|editori|comment|opinion|tend[eê]ncias|artigo|coluna|leader", re.I)
FORA = re.compile(r"esporte|sport|hor[oó]scopo|cruzad|puzzle|crossword|sudoku|classificad|tv\b|televis|weather|tempo\b|loteria|obitu", re.I)
TETO_POR_JORNAL = 45


def selecionar_para_indice(mats):
    """Índices das matérias que entram no índice: as longas e as de opinião, sem esporte/passatempos, até o teto."""
    cand = []
    for i, m in enumerate(mats):
        n = len(m["texto"])
        opiniao = bool(OPINIAO.search(m["caderno"] + " " + m["titulo"][:40]))
        sem_titulo = m["titulo"].startswith("(sem")
        if FORA.search(m["caderno"]) or (sem_titulo and n < 3000) or n < (800 if opiniao else 1500):
            continue
        cand.append((opiniao, n, i))
    fixas = [i for op, n, i in cand if op][:12]
    resto = [i for op, n, i in sorted(cand, key=lambda c: -c[1]) if i not in fixas][: TETO_POR_JORNAL - len(fixas)]
    return sorted(fixas + resto)


# ---------------------------------------------------------------- comandos
def pasta(tipo, data):
    return os.path.join(ARQUIVO, tipo, data), os.path.join(CACHE, tipo, data)


def indexar(tipo, data, forcar=False):
    origem, destino = pasta(tipo, data)
    if not os.path.isdir(origem):
        sys.exit(f"Sem PDFs em {origem}")
    os.makedirs(destino, exist_ok=True)
    usados, linhas_idx, resumo = set(), [], []
    for fn in sorted(os.listdir(origem)):
        m = re.match(r"^(.*) - \d{4}-\d{2}-\d{2}\.pdf$", fn)
        if not m:
            continue
        veiculo = m.group(1)
        cod = codigo(veiculo, usados)
        pdf = os.path.join(origem, fn)
        cache = os.path.join(destino, f"{cod}.json")
        dados = None
        if not forcar and os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(pdf):
            dados = json.load(open(cache, encoding="utf-8"))
            if dados.get("versao") != VERSAO:
                dados = None
        if dados is None:
            dados = processar_pdf(pdf, veiculo)
            dados.update({"versao": VERSAO, "codigo": cod, "pdf": fn})
            json.dump(dados, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
        mats = dados["materias"]
        escolhidas = selecionar_para_indice(mats)
        resumo.append(f"{cod} = {veiculo} · {dados['paginas']} págs ({dados['paginas_ocr']} por OCR) · "
                      f"{len(escolhidas)} de {len(mats)} trechos no índice")
        linhas_idx.append(f"\n## {cod} · {veiculo}")
        for i in escolhidas:
            mt = mats[i]
            aut = f" · {mt['autor']}" if mt["autor"] else ""
            cad = f" {mt['caderno']}" if mt["caderno"] else ""
            linhas_idx.append(f"{cod}:{i} p{mt['pag']}{cad} | {mt['titulo'][:100]}{aut} | {len(mt['texto']) // 1000}k | {mt['texto'][:100]}")
    texto = f"# Índice de {tipo.lower()} · {data}\n" + "\n".join(resumo) + "\n" + "\n".join(linhas_idx) + "\n"
    open(os.path.join(destino, "indice.md"), "w", encoding="utf-8").write(texto)
    return texto


def carregar(tipo, data):
    _, destino = pasta(tipo, data)
    if not os.path.isdir(destino):
        sys.exit(f"Índice ainda não gerado para {tipo}/{data}: rode o comando indexar.")
    return {f[:-5]: json.load(open(os.path.join(destino, f), encoding="utf-8"))
            for f in os.listdir(destino) if f.endswith(".json")}


def ler(tipo, data, ids, maximo):
    base = carregar(tipo, data)
    for ident in [i.strip() for i in ids.split(",") if i.strip()]:
        cod, _, n = ident.partition(":")
        d = base.get(cod.upper())
        if not d or not n.isdigit() or int(n) >= len(d["materias"]):
            print(f"\n### {ident}: não encontrado")
            continue
        m = d["materias"][int(n)]
        print(f"\n### {ident} · {d['veiculo']} · p{m['pag']} {m['caderno']} · {m['titulo']}" + (f" · {m['autor']}" if m["autor"] else ""))
        t = m["texto"]
        print(t[:maximo] + (f" […+{len(t) - maximo} caracteres]" if len(t) > maximo else ""))


def paginas(tipo, data, jornal, pags, maximo):
    d = carregar(tipo, data).get(jornal.upper())
    if not d:
        sys.exit(f"Jornal {jornal} não está no índice.")
    for p in [int(x) for x in pags.split(",") if x.strip().isdigit()]:
        txt = " ".join(f"[{m['titulo']}] {m['texto']}" for m in d["materias"] if m["pag"] == p)
        print(f"\n### {jornal.upper()} p{p}\n{txt[:maximo]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=["indexar", "ler", "paginas"])
    ap.add_argument("--data", default=hoje_sp())
    ap.add_argument("--tipo", default="Jornais", choices=["Jornais", "Revistas"])
    ap.add_argument("--ids", default="")
    ap.add_argument("--jornal", default="")
    ap.add_argument("--pags", default="")
    ap.add_argument("--max", type=int, default=9000)
    ap.add_argument("--forcar", action="store_true")
    a = ap.parse_args()
    if a.comando == "indexar":
        print(indexar(a.tipo, a.data, a.forcar))
    elif a.comando == "ler":
        ler(a.tipo, a.data, a.ids, a.max)
    else:
        paginas(a.tipo, a.data, a.jornal, a.pags, a.max)


if __name__ == "__main__":
    main()
