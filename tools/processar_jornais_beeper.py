#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/processar_jornais_beeper.py
---------------------------------
Integração direta com o Beeper Desktop no macOS para:
1. Listar e monitorar jornais e revistas nos canais 'Jornais BR', 'International Newspapers' e 'Jornais e Revistas 4.0'.
2. Executar download sob demanda via Beeper Client API local (localhost:23373) usando OAuth PKCE.
3. Extrair texto completo de múltiplas páginas (PyMuPDF para digitais e Apple Vision OCR para escaneados).
4. Fornecer 3 perfis editoriais de priorização para a Faixa Oculta:
   - --perfil diario: Big 4 Nacional (Valor, Folha, Estadão, O Globo) + Big 4 Internacional (WaPo, Guardian, FT, The Times)
   - --perfil semana: Piauí, The Economist, The New Yorker, CartaCapital, FT Weekend, Valor EU&
   - --perfil cultura: NYT Book Review, Veja Rio, Rolling Stone, NYT Magazine
5. Popular o Modo Leitor (#texto) com os destaques, editoriais e principais reportagens (5 a 7 matérias completas por jornal, traduzidas quando internacionais), SEM expor arquivos PDF brutos na interface.
"""

import os
import re
import sys
import ssl
import json
import shutil
import sqlite3
import hashlib
import base64
import urllib.request
import urllib.parse
import subprocess
from datetime import datetime

BEEPER_DIR = os.path.expanduser("~/Library/Application Support/BeeperTexts")
DB_PATH = os.path.join(BEEPER_DIR, "index.db")
MEDIA_DIR = os.path.join(BEEPER_DIR, "media", "local.beeper.com")
TOKEN_FILE = os.path.expanduser("~/.beeper_token.json")
BEEPER_BASE_URL = "http://localhost:23373"
# O projeto fica em "Meu Drive/Antigravity/Radar Cultural"; os PDFs, em "Meu Drive/Faixa Oculta PDFs".
PDF_ARCHIVE_DIR = os.environ.get("FAIXA_PDF_ARCHIVE_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "..", "Faixa Oculta PDFs"
)
PDF_ARCHIVE_DIR = os.path.normpath(PDF_ARCHIVE_DIR)


def obter_url_pdf_drive(caminho_drive, aguardar_s=5):
    """Extrai o File ID sincronizado pelo Google Drive for Desktop via xattr e devolve link privado de 1 clique."""
    if not caminho_drive or not os.path.exists(caminho_drive):
        return None
    import time
    tentativas = max(1, int(aguardar_s * 2))
    for i in range(tentativas):
        try:
            proc = subprocess.run(
                ["xattr", "-p", "com.google.drivefs.item-id#S", caminho_drive],
                capture_output=True, text=True, timeout=4
            )
            fid = (proc.stdout or "").strip()
            if fid and re.match(r"^[A-Za-z0-9_\-]{15,}$", fid):
                return f"https://drive.google.com/file/d/{fid}/view"
        except Exception:
            pass
        if i + 1 < tentativas:
            time.sleep(0.5)
    return None


def resolver_url_pdf_drive_existente(veiculo, data_iso="", perfil_nome="diario"):
    """Localiza o PDF arquivado no Meu Drive para o veículo/data (com tolerância de ±4 dias p/ semanários) e retorna url_pdf."""
    import glob
    from datetime import timedelta
    pasta_tipo = "Revistas" if perfil_nome == "semana" else "Jornais"
    nome_safe = re.sub(r'[\\/:*?"<>|]+', "-", str(veiculo)).strip()
    datas_tentar = []
    if data_iso and re.match(r"^\d{4}-\d{2}-\d{2}$", str(data_iso)[:10]):
        base_dt = datetime.strptime(str(data_iso)[:10], "%Y-%m-%d").date()
        janela = range(0, -10, -1) if perfil_nome == "semana" else [0, -1, 1, -2]
        for d_off in janela:
            datas_tentar.append((base_dt + timedelta(days=d_off)).strftime("%Y-%m-%d"))
    for dt_s in datas_tentar:
        cand = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, dt_s, f"{nome_safe} - {dt_s}.pdf")
        if os.path.exists(cand):
            u = obter_url_pdf_drive(cand, aguardar_s=1)
            if u:
                return u
    # Busca ampla pelo prefixo do veículo na subpasta mais recente se não bateu data exata
    padrao = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, "*", f"{nome_safe} - *.pdf")
    achados = sorted(glob.glob(padrao), reverse=True)
    if achados and perfil_nome == "semana":
        return obter_url_pdf_drive(achados[0], aguardar_s=1)
    return None


def _arquivar_pdf_drive(veiculo, caminho_local, perfil_nome, data_msg=""):
    """Copia o PDF baixado com nome legível para a pasta privada no Google Drive (fora do repo Git)."""
    try:
        if not caminho_local or not os.path.exists(caminho_local):
            return None
        sz = os.path.getsize(caminho_local)
        if sz < 10240:
            return None
        pasta_tipo = "Revistas" if perfil_nome == "semana" else "Jornais"
        data_sub = (data_msg or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", data_sub):
            data_sub = datetime.now().strftime("%Y-%m-%d")
        nome_safe = re.sub(r'[\\/:*?"<>|]+', "-", str(veiculo)).strip()
        dest_dir = os.path.join(PDF_ARCHIVE_DIR, pasta_tipo, data_sub)
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, f"{nome_safe} - {data_sub}.pdf")
        if os.path.exists(dest_path) and os.path.getsize(dest_path) == sz:
            return dest_path
        shutil.copy2(caminho_local, dest_path)
        return dest_path
    except Exception as e:
        log(f"     Aviso ao arquivar PDF no Meu Drive ({veiculo}): {e}")
        return None

PRESS_ROOMS = [
    "!iq3RLvh1JnfH6vJzkvaL:beeper.local",  # Jornais BR
    "!Q3EN2ZSkzkir8tYnRU7t:beeper.local",  # International Newspapers
    "!tFgakhGBTv3CNjiYMdkM:beeper.local",  # Jornais e Revistas 4.0
    "!CKYQw8EzDcJJW9ZBUqB7:beeper.local",  # IELTS Newspapers & Magazines
    "!I86rARDr2VolnIjl9pki:beeper.local",  # Jornais e Revistas 3.0
    "!0nZuyBr37onTMYp69CUi:beeper.local",  # Revista Jacobina
]

KNOWN_ROOM_NAMES = {
    "!iq3RLvh1JnfH6vJzkvaL:beeper.local": "Jornais BR",
    "!Q3EN2ZSkzkir8tYnRU7t:beeper.local": "International Newspapers",
    "!tFgakhGBTv3CNjiYMdkM:beeper.local": "Jornais e Revistas 4.0",
    "!CKYQw8EzDcJJW9ZBUqB7:beeper.local": "IELTS Newspapers & Magazines",
    "!I86rARDr2VolnIjl9pki:beeper.local": "Jornais e Revistas 3.0",
    "!0nZuyBr37onTMYp69CUi:beeper.local": "Revista Jacobina",
}

SITES_OFICIAIS = {
    "Folha de S.Paulo": "https://www.folha.uol.com.br",
    "O Estado de S. Paulo": "https://www.estadao.com.br",
    "O Globo": "https://oglobo.globo.com",
    "Valor Econômico": "https://valor.globo.com",
    "Valor Econômico · EU&": "https://valor.globo.com/eu-e/",
    "The New York Times": "https://www.nytimes.com",
    "The Washington Post": "https://www.washingtonpost.com",
    "The Guardian": "https://www.theguardian.com",
    "The Observer": "https://www.theguardian.com/observer",
    "Financial Times": "https://www.ft.com",
    "The Times UK": "https://www.thetimes.com",
    "Le Monde": "https://www.lemonde.fr",
    "The Economist": "https://www.economist.com",
    "Foreign Affairs": "https://www.foreignaffairs.com",
    "Foreign Policy": "https://foreignpolicy.com",
    "The New Yorker": "https://www.newyorker.com",
    "The Atlantic": "https://www.theatlantic.com",
    "Revista piauí": "https://piaui.uol.com.br",
    "Le Monde Diplomatique Brasil": "https://diplomatique.org.br",
    "Quatro Cinco Um": "https://quatrocincoum.com.br",
    "CartaCapital": "https://www.cartacapital.com.br",
    "Pesquisa FAPESP": "https://revistapesquisa.fapesp.br",
    "Revista Oeste": "https://revistaoeste.com",
    "Revista Fórum": "https://revistaforum.com.br",
    "Veja": "https://veja.abril.com.br",
    "The New York Times Magazine": "https://www.nytimes.com/section/magazine",
    "FT Weekend Magazine": "https://www.ft.com/magazine",
    "NYT Book Review": "https://www.nytimes.com/section/books/review",
    "Time": "https://time.com",
    "Newsweek": "https://www.newsweek.com",
}

PAISES_POR_JORNAL = {
    "Folha de S.Paulo": "Brasil",
    "O Estado de S. Paulo": "Brasil",
    "O Globo": "Brasil",
    "Valor Econômico": "Brasil",
    "Valor Econômico · EU&": "Brasil",
    "The New York Times": "Estados Unidos",
    "The Washington Post": "Estados Unidos",
    "The Guardian": "Reino Unido",
    "The Observer": "Reino Unido",
    "Financial Times": "Reino Unido / EUA",
    "The Times UK": "Reino Unido",
    "Le Monde": "França",
    "The Economist": "Reino Unido / Global",
    "Foreign Affairs": "Estados Unidos / Global",
    "Foreign Policy": "Estados Unidos / Global",
    "The New Yorker": "Estados Unidos",
    "The Atlantic": "Estados Unidos",
    "The New York Times Magazine": "Estados Unidos",
    "FT Weekend Magazine": "Reino Unido",
    "NYT Book Review": "Estados Unidos",
    "Revista piauí": "Brasil",
    "Le Monde Diplomatique Brasil": "Brasil",
    "Quatro Cinco Um": "Brasil",
    "CartaCapital": "Brasil",
    "Pesquisa FAPESP": "Brasil",
    "Revista Oeste": "Brasil",
    "Revista Fórum": "Brasil",
    "Veja": "Brasil",
    "Time": "Estados Unidos / Global",
    "Newsweek": "Estados Unidos / Global",
}

PERIODICIDADE_REVISTAS = {
    "Revista piauí": "Mensal",
    "Le Monde Diplomatique Brasil": "Mensal",
    "Quatro Cinco Um": "Mensal",
    "Pesquisa FAPESP": "Mensal",
    "The Atlantic": "Mensal",
    "Foreign Affairs": "Bimestral",
    "Foreign Policy": "Trimestral",
    "The Economist": "Semanal",
    "The New Yorker": "Semanal",
    "CartaCapital": "Semanal",
    "Valor Econômico · EU&": "Semanal",
    "Veja": "Semanal",
    "Revista Oeste": "Semanal",
    "Revista Fórum": "Semanal",
    "FT Weekend Magazine": "Semanal",
    "The New York Times Magazine": "Semanal",
    "NYT Book Review": "Semanal",
    "The Observer": "Semanal",
    "Time": "Semanal",
    "Newsweek": "Semanal",
}

REVISTAS_ESSENCIAIS_ORDEM = [
    "Revista piauí",
    "The Economist",
    "Foreign Affairs",
    "Foreign Policy",
    "Le Monde Diplomatique Brasil",
    "The New Yorker",
    "The Atlantic",
    "Quatro Cinco Um",
    "Pesquisa FAPESP",
]

PERFIS_CONFIG = {
    "diario": {
        "nacional": [
            ("Folha de S.Paulo", ["folha de s paulo", "folha de s.paulo", "folha de sp", "folha de são paulo", "folha de sao paulo"]),
            ("O Estado de S. Paulo", ["estado de s paulo", "estado de s.paulo", "estadao", "estadão"]),
            ("O Globo", ["o globo - hd", "o globo – hd", "o globo- hd", "o globo‐ hd", "o globo -  hd", "o globo hd"]),
            ("Valor Econômico", ["valor econômico", "valor economico"])
        ],
        "internacional": [
            ("Financial Times", ["financial times", "ft us", "ft uk", "ft eu", "ft me", "ft asia", "ft europe"]),
            ("The Washington Post", ["the washington post", "washington post", "the-washington-post"]),
            ("The Guardian", ["the guardian", "the-guardian", "guardian uk", "the observer"]),
            ("The Times UK", ["the times uk", "the-times-uk", "the times -"]),
            ("The New York Times", ["nyt ", "nyt_", "the new york times", "the-new-york-times"]),
            ("Le Monde", ["le monde", "lemonde", "le-monde"])
        ]
    },
    "semana": {
        "nacional": [
            ("Revista piauí", ["piauí", "piaui"]),
            ("Le Monde Diplomatique Brasil", ["diplomatique"]),
            ("Quatro Cinco Um", ["quatro cinco um"]),
            ("Pesquisa FAPESP", ["pesquisa fapesp"]),
            ("CartaCapital", ["carta capital", "cartacapital"]),
            ("Valor Econômico · EU&", ["eu&", "valor econômico- eu&", "valor econômico‐ eu&"]),
            ("Veja", ["veja digital", "revista veja-", "veja rio"]),
            ("Revista Oeste", ["revista oeste"]),
            ("Revista Fórum", ["revista forum", "revista fórum"])
        ],
        "internacional": [
            ("The Economist", ["the economist"]),
            ("Foreign Affairs", ["foreign affairs", "foreign-affairs"]),
            ("Foreign Policy", ["foreign policy", "foreign-policy"]),
            ("The New Yorker", ["the new yorker"]),
            ("The Atlantic", ["the atlantic"]),
            ("The New York Times Magazine", ["nyt magazine", "nytimes magazine"]),
            ("The Observer", ["the observer"]),
            ("FT Weekend Magazine", ["ft weekend", "ft magazine", "weekend magazine"]),
            ("Time", ["time magazine", "time -", "time_"]),
            ("Newsweek", ["newsweek"]),
            ("NYT Book Review", ["nytbr", "book review"])
        ]
    },
    "cultura": {
        "nacional": [
            ("Veja Rio", ["veja rio"]),
            ("Rolling Stone Brasil", ["rolling stone"])
        ],
        "internacional": [
            ("NYT Book Review", ["book review", "nytbr"]),
            ("NYT Magazine", ["nyt magazine"])
        ]
    }
}

EXCLUSOES_DIARIO = (
    "magazine", "style", "nytbr", "book review", "sunday sections",
    "how to spend it", "piracicaba", "pernambuco", "barra", "niteroi", "niterói", "ela-",
    "eu&", "empresas & negócios", "empresas & negocios", "previsões da semana", "previsoes da semana",
    "signos", "suplemento", "cartacapital", "carta capital", "piaui", "piauí", "economist", "new yorker"
)

PADROES_CABECALHO_LIXO = [
    r"^(segunda|terça|quarta|quinta|sexta|sábado|domingo)[- ]?(feira)?\b",
    r"^irineu marinho",
    r"^roberto marinho",
    r"^princípios editoriais",
    r"^presidente:\s*joão roberto",
    r"^from £\d",
    r"^prices may vary",
    r"^democracy dies in darkness",
    r"^for home delivery",
    r"^printed in london",
    r"^the washington post\s*[•|/]",
    r"^the guardian\s+(saturday|sunday|monday|tuesday|wednesday|thursday|friday)",
    r"^the sunday times\s+november",
    r"^ftweekend$",
    r"^índice de empresas citadas",
    r"^variação dos indicadores",
    r"^assinantes podem liberar",
    r"^você tem \d+ acessos",
]


_BOILERPLATE_LEITOR = (
    "siga esta seção",
    "follow this section",
    "a edição contemporânea do ",
    "acesso à íntegra da reportagem",
    "o despacho original publicado",
    "para conferir a apuração em língua",
)


def _sanitizar_paragrafos_leitor(paras):
    """Remove ruído de UI, boilerplate proibido e URLs cruas inline dos parágrafos do Leitor."""
    if not paras:
        return []
    if isinstance(paras, str):
        lista = [paras]
    elif isinstance(paras, (list, tuple)):
        lista = list(paras)
    else:
        return []
    limpos = []
    for item in lista:
        if item is None:
            continue
        p = str(item).strip()
        if not p:
            continue
        p_low = p.lower()
        if any(marker in p_low for marker in _BOILERPLATE_LEITOR):
            continue
        # Remove URLs cruas inline (inclusive entre parênteses/colchetes) e limpa vazios/espaços sobrando
        p = re.sub(r"\(\s*https?://[^)\s]+\s*\)", "", p)
        p = re.sub(r"\[\s*https?://[^\]\s]+\s*\]", "", p)
        p = re.sub(r"https?://\S+", "", p)
        p = re.sub(r"\(\s*\)", "", p)
        p = re.sub(r"\[\s*\]", "", p)
        p = re.sub(r"\s+([,.;:!?])", r"\1", p)
        p = re.sub(r"\s{2,}", " ", p).strip()
        if not p or not re.search(r"[A-Za-zÀ-ÿ0-9]", p):
            continue
        limpos.append(p)
    return limpos


def _sanitizar_publicacao(pub):
    """Aplica sanitização de parágrafos em todos os campos textuais de um jornal ou revista."""
    if not isinstance(pub, dict):
        return pub
    if "resumo_edicao" in pub and pub["resumo_edicao"]:
        pub["resumo_edicao"] = _sanitizar_paragrafos_leitor(pub["resumo_edicao"])
    if "panorama_critico" in pub and pub["panorama_critico"]:
        pub["panorama_critico"] = _sanitizar_paragrafos_leitor(pub["panorama_critico"])
    if isinstance(pub.get("editorial"), dict) and pub["editorial"].get("texto"):
        pub["editorial"]["texto"] = _sanitizar_paragrafos_leitor(pub["editorial"]["texto"])
    for rep in pub.get("reportagens", []) or []:
        if not isinstance(rep, dict):
            continue
        if "texto_integral" in rep and rep["texto_integral"]:
            rep["texto_integral"] = _sanitizar_paragrafos_leitor(rep["texto_integral"])
        if "texto" in rep and rep["texto"]:
            rep["texto"] = _sanitizar_paragrafos_leitor(rep["texto"])
        if "pontos" in rep and rep["pontos"]:
            rep["pontos"] = _sanitizar_paragrafos_leitor(rep["pontos"])
    for col in pub.get("colunistas", []) or []:
        if not isinstance(col, dict):
            continue
        if "texto_integral" in col and col["texto_integral"]:
            col["texto_integral"] = _sanitizar_paragrafos_leitor(col["texto_integral"])
        if "texto" in col and col["texto"]:
            col["texto"] = _sanitizar_paragrafos_leitor(col["texto"])
    return pub


def sintetizar_destaques_jornais(manchetes_auto):
    """Agrupa deterministicamente manchetes/reportagens reais de jornais distintos em até 4 dossiês canônicos."""
    if not manchetes_auto:
        return []

    buckets_cfg = [
        (
            "Economia & Mercados",
            (
                "econom", "juro", "infla", "fiscal", "dívida", "divida", "mercado", "banco",
                "dólar", "dolar", "pib", "tarifa", "orçamento", "orcamento", "fazenda",
                "tax", "budget", "market", "bank", "rate", "trade", "gdp", "fed", "ecb",
                "dollar", "investment", "inflation", "debt", "revenue", "price", "growth",
            ),
        ),
        (
            "Política & Instituições",
            (
                "govern", "congresso", "senad", "câmara", "camara", "stf", "eleiç", "eleic",
                "president", "ministr", "partid", "reform", "tribunal", "justiç", "justic",
                "parliament", "senate", "vote", "election", "court", "white house", "trump",
                "lula", "congress", "minister", "coalition", "law", "bill", "supreme",
            ),
        ),
        (
            "Mundo & Geopolítica",
            (
                "guerra", "conflito", "ucrânia", "ucrania", "rússia", "russia", "china",
                "gaza", "israel", "irã", "ira", "otan", "onu", "diplomac", "europa", "eua",
                "war", "conflict", "ukraine", "middle east", "nato", "diplomacy", "europe",
                "iran", "peace", "ceasefire", "tariff", "border", "global", "foreign",
            ),
        ),
        (
            "Sociedade, Ciência & Cultura",
            (
                "clima", "saúde", "saude", "ciência", "ciencia", "educa", "cultura", "arte",
                "livro", "filme", "energia", "tecnolog", "inteligência artificial", " ia ",
                "climate", "health", "science", "culture", "education", "energy", "tech",
                "ai ", "book", "film", "city", "public", "social",
            ),
        ),
    ]

    candidatos = []
    vistos = set()
    for m in manchetes_auto:
        if not isinstance(m, dict):
            continue
        j_nome = (m.get("jornal") or m.get("revista") or "").strip()
        if not j_nome:
            continue
        escopo = m.get("escopo", "nacional")
        pais = m.get("pais") or PAISES_POR_JORNAL.get(j_nome, "Brasil" if escopo == "nacional" else "Internacional")
        site = m.get("site") or SITES_OFICIAIS.get(j_nome, "")
        reps = m.get("reportagens") or []
        tit = (m.get("manchete") or (reps[0].get("titulo") if reps else "") or "").strip()
        resumo_p = _sanitizar_paragrafos_leitor(
            (reps[0].get("texto_integral") if reps else None)
            or m.get("resumo_edicao")
            or ([m.get("nota")] if m.get("nota") else [])
        )
        url = (reps[0].get("url") if reps and reps[0].get("url") else "") or site
        if tit and (j_nome, tit.lower()[:60]) not in vistos:
            vistos.add((j_nome, tit.lower()[:60]))
            candidatos.append({
                "jornal": j_nome,
                "pais": pais,
                "escopo": escopo,
                "titulo": tit,
                "resumo": resumo_p[0] if resumo_p else (m.get("nota") or tit),
                "texto_integral": resumo_p[:3] if resumo_p else [tit],
                "url": url,
            })

    if not candidatos:
        return []

    grupos = {nome: [] for nome, _ in buckets_cfg}
    sobras = []
    for c in candidatos:
        alvo = f"{c['titulo']} {c['resumo']}".lower()
        melhor_nome = None
        melhor_score = 0
        for b_nome, kws in buckets_cfg:
            sc = sum(1 for kw in kws if kw in alvo)
            if sc > melhor_score:
                melhor_score = sc
                melhor_nome = b_nome
        if melhor_nome and melhor_score > 0:
            grupos[melhor_nome].append(c)
        else:
            sobras.append(c)

    for c in sobras:
        # Aloca no bucket com menos itens para garantir cobertura equilibrada
        menor = min(grupos.keys(), key=lambda k: len(grupos[k]))
        grupos[menor].append(c)

    # Se algum bucket ficou vazio mas há buckets com mais de 2 itens, redistribui 1 item
    for b_nome, _ in buckets_cfg:
        if not grupos[b_nome]:
            doador = max(grupos.keys(), key=lambda k: len(grupos[k]))
            if len(grupos[doador]) > 1:
                grupos[b_nome].append(grupos[doador].pop())

    dossies = []
    for b_nome, _ in buckets_cfg:
        itens_b = grupos[b_nome]
        if not itens_b:
            continue
        # Prioriza jornais distintos no mesmo dossiê
        selecionados = []
        j_vistos = set()
        for it in itens_b:
            if it["jornal"] not in j_vistos:
                selecionados.append(it)
                j_vistos.add(it["jornal"])
            if len(selecionados) >= 5:
                break
        nomes_jornais = [it["jornal"] for it in selecionados]
        tit_principal = selecionados[0]["titulo"]
        tit_dossie = tit_principal if len(selecionados) == 1 else f"{b_nome}: {tit_principal[:110]}"
        trechos = [f"Na cobertura de {it['jornal']}, o destaque é \"{it['titulo']}\"." for it in selecionados[:4]]
        texto_sintese = " ".join(trechos)
        if len(selecionados) > 1:
            como_noticiaram = (
                "Convergência temática entre "
                + ", ".join(nomes_jornais)
                + ": "
                + " | ".join(f"{it['jornal']} destaca \"{it['titulo'][:85]}\"" for it in selecionados[:4])
                + "."
            )
        else:
            como_noticiaram = f"{nomes_jornais[0]} abriu a pauta com enfoque em \"{tit_principal[:110]}\"."
        analise = (
            f"Fato: {len(selecionados)} veículo(s) ({', '.join(nomes_jornais)}) pautaram este eixo na edição impressa. "
            "Bastidor: o recorte comparado evidencia prioridades distintas entre imprensa nacional e internacional; "
            "detalhes documentais adicionais devem ser acompanhados nas matérias integrais de cada jornal."
        )
        paras_completo = _sanitizar_paragrafos_leitor(
            [texto_sintese, como_noticiaram, analise]
            + [f"{it['jornal']}: {it['resumo']}" for it in selecionados[:4]]
        )
        fontes = []
        for it in selecionados:
            fontes.append({
                "fonte": it["jornal"],
                "veiculo": it["jornal"],
                "perfil": f"{it['pais']} · {'imprensa nacional' if it['escopo'] == 'nacional' else 'imprensa internacional'}",
                "enfoque": f"Capa/destaque sobre {it['titulo'][:100]}",
                "url": it["url"],
                "titulo": it["titulo"],
                "texto_integral": it["texto_integral"],
            })
        dossies.append({
            "editoria": b_nome,
            "titulo": tit_dossie,
            "texto": texto_sintese,
            "como_noticiaram": como_noticiaram,
            "analise": analise,
            "jornais": nomes_jornais,
            "texto_completo": paras_completo,
            "fontes": fontes,
        })
        if len(dossies) >= 4:
            break
    return dossies


def _normalizar_destaques_jornais(destaques, manchetes_auto=None):
    """Converte destaques legados ({tema, resumo, veiculos, convergencia, divergencia}) para o schema canônico."""
    manchetes_auto = manchetes_auto or []
    if not isinstance(destaques, list) or not destaques:
        return sintetizar_destaques_jornais(manchetes_auto)

    mapa_jornais = {}
    for m in manchetes_auto:
        if isinstance(m, dict):
            jn = (m.get("jornal") or m.get("revista") or "").strip()
            if jn:
                mapa_jornais[jn] = m

    normalizados = []
    for d in destaques:
        if not isinstance(d, dict):
            continue
        editoria = str(d.get("editoria") or d.get("tema") or "Impresso").strip()
        titulo = str(d.get("titulo") or d.get("tema") or "Destaque da banca impressa").strip()

        jornais_raw = d.get("jornais") or d.get("veiculos") or []
        if isinstance(jornais_raw, str):
            jornais = [j.strip() for j in re.split(r"[,;/]+", jornais_raw) if j.strip()]
        else:
            jornais = [str(j).strip() for j in jornais_raw if str(j).strip()]

        resumo_raw = d.get("resumo")
        if isinstance(d.get("texto"), str) and d.get("texto").strip():
            texto = d["texto"].strip()
        elif isinstance(resumo_raw, str) and resumo_raw.strip():
            texto = resumo_raw.strip()
        elif isinstance(resumo_raw, list) and resumo_raw:
            texto = " ".join(_sanitizar_paragrafos_leitor(resumo_raw[:2])).strip()
        else:
            texto = f"Síntese cruzada dos jornais {', '.join(jornais) or 'da banca'} sobre {titulo}."
        texto_limpo = _sanitizar_paragrafos_leitor([texto])
        texto = texto_limpo[0] if texto_limpo else titulo

        conv = str(d.get("convergencia") or "").strip()
        div = str(d.get("divergencia") or "").strip()
        if isinstance(d.get("como_noticiaram"), str) and d.get("como_noticiaram").strip():
            como_noticiaram = d["como_noticiaram"].strip()
        else:
            partes_cn = []
            if conv:
                partes_cn.append(f"Convergência: {conv}")
            if div:
                partes_cn.append(f"Divergência: {div}")
            como_noticiaram = " ".join(partes_cn).strip() or (
                f"Cobertura comparada entre {', '.join(jornais)} na edição impressa."
                if jornais
                else "Cobertura comparada entre os diários processados."
            )
        cn_limpo = _sanitizar_paragrafos_leitor([como_noticiaram])
        como_noticiaram = cn_limpo[0] if cn_limpo else como_noticiaram

        if isinstance(d.get("analise"), str) and d.get("analise").strip():
            analise = d["analise"].strip()
        elif div:
            analise = f"Fato: tema central da banca do dia. Opinião/Divergência editorial: {div}"
        elif conv:
            analise = f"Fato: convergência editorial registrada entre os diários — {conv}"
        else:
            analise = f"Fato: dossiê consolidado a partir de {', '.join(jornais) or 'fontes impressas da edição'}."
        an_limpo = _sanitizar_paragrafos_leitor([analise])
        analise = an_limpo[0] if an_limpo else analise

        if isinstance(d.get("texto_completo"), list) and d.get("texto_completo"):
            texto_completo = _sanitizar_paragrafos_leitor(d["texto_completo"])
        elif isinstance(resumo_raw, list) and resumo_raw:
            texto_completo = _sanitizar_paragrafos_leitor(list(resumo_raw) + [como_noticiaram, analise])
        else:
            texto_completo = _sanitizar_paragrafos_leitor([texto, como_noticiaram, analise])
        if not texto_completo:
            texto_completo = [texto]

        fontes_raw = d.get("fontes")
        if isinstance(fontes_raw, list) and fontes_raw:
            fontes = fontes_raw
        else:
            fontes = []
            for jn in jornais:
                m = mapa_jornais.get(jn, {})
                reps_m = m.get("reportagens") or []
                escopo_m = m.get("escopo", "nacional")
                pais_m = m.get("pais") or PAISES_POR_JORNAL.get(jn, "Brasil" if escopo_m == "nacional" else "Internacional")
                url_m = (reps_m[0].get("url") if reps_m and reps_m[0].get("url") else "") or m.get("site") or SITES_OFICIAIS.get(jn, "")
                tit_m = m.get("manchete") or (reps_m[0].get("titulo") if reps_m else titulo)
                ti_m = _sanitizar_paragrafos_leitor(
                    (reps_m[0].get("texto_integral") if reps_m else None)
                    or m.get("resumo_edicao")
                    or [texto]
                )
                fontes.append({
                    "fonte": jn,
                    "veiculo": jn,
                    "perfil": f"{pais_m} · {'imprensa nacional' if escopo_m == 'nacional' else 'imprensa internacional'}",
                    "enfoque": f"Abordagem de {jn} sobre {editoria}",
                    "url": url_m,
                    "titulo": tit_m,
                    "texto_integral": ti_m or [texto],
                })

        normalizados.append({
            "editoria": editoria,
            "titulo": titulo,
            "texto": texto,
            "como_noticiaram": como_noticiaram,
            "analise": analise,
            "jornais": jornais,
            "texto_completo": texto_completo,
            "fontes": fontes,
        })

    if not normalizados:
        return sintetizar_destaques_jornais(manchetes_auto)
    return normalizados


def log(msg):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [BeeperPress] {msg}", flush=True)


try:
    from tools import gemini_client
except ImportError:
    import gemini_client


def _obter_gemini_key():
    return gemini_client.obter_api_key()


def traduzir_pt(texto):
    """Traduz textos de jornais internacionais delegando ao cliente unificado."""
    return gemini_client.traduzir_texto_resiliente(texto, de="auto", para="pt-BR")


def obter_edicao_lemonde_rss():
    """Gera a estrutura completa do Le Monde a partir do RSS de despacho internacional em tempo real."""
    import html
    import xml.etree.ElementTree as ET
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(
        "https://www.lemonde.fr/international/rss_full.xml",
        headers={"User-Agent": "FaixaOcultaBot/2.0 (contact@faixaoculta.com)"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            tree = ET.fromstring(resp.read())
            items = tree.findall(".//item")
    except Exception as e:
        log(f"Aviso ao consultar Le Monde RSS: {e}")
        return None

    if not items:
        return None

    def _limpar_html_paragrafos(raw_html):
        if not raw_html:
            return []
        txt = html.unescape(raw_html)
        txt = re.sub(r"</p\s*>|<br\s*/?>", "\n\n", txt, flags=re.IGNORECASE)
        txt = re.sub(r"<[^>]+>", " ", txt)
        paras = []
        for bloco in re.split(r"\n\s*\n", txt):
            p = re.sub(r"\s+", " ", bloco).strip()
            if p:
                paras.append(p)
        return paras

    reportagens = []
    content_ns = "{http://purl.org/rss/1.0/modules/content/}encoded"
    for it in items:
        if len(reportagens) >= 5:
            break

        t_el = it.find("title")
        desc_el = it.find("description")
        link_el = it.find("link")
        content_el = it.find(content_ns)

        link = ((link_el.text if link_el is not None else "") or "https://www.lemonde.fr").strip()
        link_low = link.lower()
        if "/flux-video-immersif/video/" in link_low or "/video/" in link_low:
            continue

        t_orig = ((t_el.text if t_el is not None else "") or "").strip()
        desc = ((desc_el.text if desc_el is not None else "") or "").strip()
        content_raw = ((content_el.text if content_el is not None else "") or "").strip()

        t_pt = traduzir_pt(t_orig) if t_orig else ""
        desc_paras = _limpar_html_paragrafos(desc)
        desc_pt = traduzir_pt(" ".join(desc_paras)) if desc_paras else ""

        content_paras = _limpar_html_paragrafos(content_raw)
        texto_integral = []
        if content_paras:
            texto_integral = [traduzir_pt(p) for p in content_paras]
        elif desc_pt:
            texto_integral = [desc_pt]

        num_paras_rss = len(texto_integral)
        caderno = "International / Resumo RSS" if num_paras_rss <= 1 else "International / Diplomatie"

        if sum(len(p) for p in texto_integral) < 150:
            texto_integral.append(
                "Despacho resumido do feed RSS do Le Monde; a cobertura completa está disponível no botão 'Ler publicação original' abaixo."
            )

        texto_integral = _sanitizar_paragrafos_leitor(texto_integral)
        if not texto_integral and desc_pt:
            texto_integral = _sanitizar_paragrafos_leitor([desc_pt])
        texto = list(texto_integral)
        lide = (desc_pt or (texto_integral[0] if texto_integral else ""))[:240]

        reportagens.append({
            "caderno": caderno,
            "pagina": str(len(reportagens) + 1),
            "autor": "Rédaction Le Monde",
            "titulo": t_pt,
            "titulo_original": t_orig,
            "lide": lide,
            "texto": texto,
            "texto_integral": texto_integral,
            "pontos": [
                f"Manchete internacional: {t_pt[:140]}",
                "Cobertura em tempo real da edição diplomática do Le Monde com foco geopolítico."
            ],
            "url": link
        })

    if not reportagens:
        return None

    m_top = reportagens[0]
    return {
        "jornal": "Le Monde",
        "pais": "França",
        "escopo": "internacional",
        "metodo_extracao": "rss_lemonde_diplomatie",
        "total_paginas": 32,
        "imagem": "capas/29bfeb27e2e608a182a75716a4e395ed.jpg",
        "site": "https://www.lemonde.fr",
        "manchete": m_top["titulo"],
        "manchete_original": m_top["titulo_original"],
        "nota": m_top["lide"][:220],
        "resumo_edicao": [
            m_top["texto"][0],
            "O Le Monde detalha neste despacho a conjuntura europeia, o avanço dos conflitos e a reconfiguração diplomática global com reportagens exclusivas."
        ],
        "editorial": {
            "titulo": f"Le Monde Éditorial: {reportagens[1]['titulo']}" if len(reportagens) > 1 else "Le Monde Éditorial: L'Europe face aux défis contemporains",
            "texto": [
                "Em seu posicionamento de hoje, a redação do Le Monde reflete sobre os rumos da diplomacia internacional e a responsabilidade das democracias ocidentais.",
                "A cobertura prioriza a defesa do direito internacional humanitário e a estabilidade nas relações multilaterais."
            ]
        },
        "reportagens": reportagens
    }


def get_access_token():
    """Recupera ou autentica para obter token Bearer do Beeper Client API local."""
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r") as f:
                data = json.load(f)
                token = data.get("access_token")
                expires_at = data.get("expires_at", 0)
                if token and datetime.now().timestamp() < expires_at - 60:
                    return token
        except Exception:
            pass

    try:
        reg_req = urllib.request.Request(
            f"{BEEPER_BASE_URL}/oauth/register",
            data=json.dumps({
                "client_name": "Faixa Oculta CLI",
                "redirect_uris": ["http://localhost:8989/callback"]
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(reg_req, timeout=5) as resp:
            client_data = json.loads(resp.read().decode("utf-8"))
            client_id = client_data["client_id"]

        verifier = "abcdefghijklmnopqrstuvwxyz0123456789-._~" + hashlib.sha256(str(datetime.now()).encode()).hexdigest()[:20]
        digest = hashlib.sha256(verifier.encode("utf-8")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")

        cb_payload = {
            "mode": "oauth2",
            "clientInfo": {
                "name": "Faixa Oculta CLI",
                "clientURI": None,
                "clientID": client_id
            },
            "scopes": ["read", "write"],
            "redirectUri": "http://localhost:8989/callback",
            "scope": "read write",
            "codeChallenge": challenge,
            "codeChallengeMethod": "S256"
        }
        cb_req = urllib.request.Request(
            f"{BEEPER_BASE_URL}/oauth/authorize/callback",
            data=json.dumps(cb_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(cb_req, timeout=5) as resp:
            code_data = json.loads(resp.read().decode("utf-8"))
            auth_code = code_data.get("code")

        if not auth_code:
            raise RuntimeError(f"Não foi possível obter authorization code: {code_data}")

        token_payload = urllib.parse.urlencode({
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": auth_code,
            "redirect_uri": "http://localhost:8989/callback",
            "code_verifier": verifier
        }).encode("utf-8")
        token_req = urllib.request.Request(
            f"{BEEPER_BASE_URL}/oauth/token",
            data=token_payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(token_req, timeout=5) as resp:
            token_resp = json.loads(resp.read().decode("utf-8"))
            access_token = token_resp["access_token"]
            expires_in = token_resp.get("expires_in", 2592000)

            with open(TOKEN_FILE, "w") as f:
                json.dump({
                    "access_token": access_token,
                    "expires_at": datetime.now().timestamp() + expires_in
                }, f)
            return access_token
    except Exception as e:
        log(f"Aviso ao autenticar no Beeper API: {e}")
        return None


def list_publications(room_key=None, limit=50):
    """Lista as publicações disponíveis no banco SQLite do Beeper."""
    if not os.path.exists(DB_PATH):
        return []

    target_rooms = PRESS_ROOMS
    if room_key == "nacional":
        target_rooms = ["!iq3RLvh1JnfH6vJzkvaL:beeper.local", "!I86rARDr2VolnIjl9pki:beeper.local"]
    elif room_key == "internacional":
        target_rooms = ["!Q3EN2ZSkzkir8tYnRU7t:beeper.local", "!CKYQw8EzDcJJW9ZBUqB7:beeper.local"]
    elif room_key == "revistas":
        target_rooms = PRESS_ROOMS

    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    cur = conn.cursor()

    publications = []
    for rid in target_rooms:
        rname = KNOWN_ROOM_NAMES.get(rid, rid)
        cur.execute("""
            SELECT timestamp, message 
            FROM mx_room_messages 
            WHERE roomID = ? AND type = 'FILE'
            ORDER BY timestamp DESC LIMIT ?
        """, (rid, limit))

        for ts, msg_str in cur.fetchall():
            try:
                msg = json.loads(msg_str)
                for att in msg.get("attachments", []):
                    fn = att.get("fileName", "sem_nome.pdf")
                    size = att.get("fileSize", 0)
                    src = att.get("srcURL", "")
                    media_id = src.replace("mxc://local.beeper.com/", "")
                    local_path = os.path.join(MEDIA_DIR, media_id)
                    baixado = os.path.exists(local_path)
                    publications.append({
                        "canal": rname,
                        "data_msg": datetime.fromtimestamp(ts / 1000.0).strftime("%Y-%m-%d %H:%M"),
                        "timestamp": ts,
                        "arquivo": fn,
                        "tamanho_mb": round(size / (1024 * 1024), 2),
                        "src_url": src,
                        "media_id": media_id,
                        "baixado": baixado,
                        "local_path": local_path if baixado else None
                    })
            except Exception:
                continue

    conn.close()
    return publications


def download_file(src_url):
    """Solicita o download do arquivo via API local do Beeper."""
    token = get_access_token()
    if not token:
        raise RuntimeError("Token de autenticação Beeper indisponível.")

    req = urllib.request.Request(
        f"{BEEPER_BASE_URL}/v1/assets/download",
        data=json.dumps({"url": src_url}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }
    )
    with urllib.request.urlopen(req, timeout=75) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        local_url = res.get("srcURL", "")
        clean_path = local_url.replace("file://", "").replace("%20", " ")
        return clean_path


def extract_text_from_pdf(pdf_path, max_pages=15, escopo="nacional"):
    """Extrai texto do PDF usando PyMuPDF; se for imagem pura, aplica OCR nativo Apple Vision."""
    import fitz

    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    pages_to_read = min(total_pages, max_pages)

    results = []
    needs_ocr = False
    manchete_font = None

    for page_idx in range(pages_to_read):
        page = doc[page_idx]
        txt = page.get_text("text")
        if page_idx == 0 and len(txt.strip()) < 50:
            needs_ocr = True
            break
        if page_idx == 0:
            try:
                d_info = page.get_text("dict")
                candidatos_fonte = []
                for b in d_info.get("blocks", []):
                    for l in b.get("lines", []):
                        spans = l.get("spans", [])
                        if not spans:
                            continue
                        max_sz = max(s.get("size", 0) for s in spans)
                        txt_l = " ".join(s.get("text", "").strip() for s in spans).strip()
                        txt_l = limpar_linha_jornal(txt_l)
                        if txt_l and len(txt_l) >= 18 and txt_l.count(" ") >= 2:
                            candidatos_fonte.append((max_sz, txt_l))
                if candidatos_fonte:
                    candidatos_fonte.sort(key=lambda x: x[0], reverse=True)
                    manchete_font = candidatos_fonte[0][1]
            except Exception:
                pass
        if len(txt.strip()) >= 80:
            results.append({
                "pagina": page_idx + 1,
                "texto": txt,
                "manchete_font": manchete_font if page_idx == 0 else None
            })

    if not needs_ocr and len(results) > 0:
        return {
            "metodo": "digital_text",
            "total_paginas": total_pages,
            "paginas_lidas": len(results),
            "manchete_font": manchete_font,
            "conteudo": results
        }

    # Se precisa de OCR, usa Apple Vision nativo via Swift
    ocr_lang = "en-US" if escopo == "internacional" else "pt-BR"
    ocr_results = []
    swift_script = """
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count > 2 else { exit(1) }
let imagePath = args[1]
let lang = args[2]

guard let img = NSImage(contentsOfFile: imagePath),
      let cgImage = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    exit(1)
}

let request = VNRecognizeTextRequest { (request, error) in
    guard let observations = request.results as? [VNRecognizedTextObservation] else { return }
    let strings = observations.compactMap { $0.topCandidates(1).first?.string }
    print(strings.joined(separator: "\\n"))
}

request.recognitionLevel = .accurate
request.recognitionLanguages = [lang, "en-US"]
request.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
try? handler.perform([request])
"""
    tmp_swift = "/tmp/apple_vision_ocr.swift"
    with open(tmp_swift, "w") as f:
        f.write(swift_script)

    for page_idx in range(min(total_pages, min(max_pages, 12))):
        page = doc[page_idx]
        pix = page.get_pixmap(dpi=150)
        tmp_img = f"/tmp/page_{page_idx+1}.png"
        pix.save(tmp_img)

        try:
            cmd = ["/usr/bin/swift", tmp_swift, tmp_img, ocr_lang]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
            ocr_text = proc.stdout.strip()
            if len(ocr_text) >= 80:
                ocr_results.append({
                    "pagina": page_idx + 1,
                    "texto": ocr_text
                })
        except Exception as e:
            log(f"Aviso no OCR da página {page_idx+1}: {e}")
        finally:
            if os.path.exists(tmp_img):
                os.remove(tmp_img)

    return {
        "metodo": "apple_vision_ocr",
        "total_paginas": total_pages,
        "paginas_lidas": len(ocr_results),
        "manchete_font": None,
        "conteudo": ocr_results
    }


def limpar_linha_jornal(linha):
    """Remove hifenização quebrada e filtra cabeçalhos/rodapés de página."""
    s = re.sub(r"\s+", " ", linha).strip()
    if len(s) < 22:
        return ""
    low = s.lower()
    for pat in PADROES_CABECALHO_LIXO:
        if re.search(pat, low):
            return ""
    # Evitar linhas sem espaços (palavras coladas por kerning de manchete no PDF)
    if len(s) > 28 and " " not in s:
        return ""
    return s


def extrair_estrutura_jornal_automatica(item, img_rel_path):
    """Extrai automaticamente manchete, editorial e 5-6 reportagens das páginas lidas do jornal."""
    v_nome = item.get("veiculo", "Jornal")
    escopo = item.get("escopo", "nacional")
    eh_int = (escopo == "internacional")
    paginas = item.get("conteudo", [])

    reportagens = []
    manchete_principal = f"Destaques da edição de {v_nome}"
    manchete_orig = None
    editorial_obj = None

    for idx_p, p_obj in enumerate(paginas):
        num_pag = p_obj.get("pagina", idx_p + 1)
        bruto = p_obj.get("texto", "")
        if len(bruto.strip()) < 350:
            continue

        # Desfazer hifenização de quebra de linha
        limpo = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", bruto)
        linhas_cruas = [limpar_linha_jornal(l) for l in limpo.split("\n")]
        linhas = [l for l in linhas_cruas if l]
        if len(linhas) < 5:
            continue

        # Identificar título candidato na página (usa manchete por tamanho de fonte na capa se disponível)
        cand_tit = p_obj.get("manchete_font") if idx_p == 0 else None
        if not cand_tit:
            for l in linhas[:10]:
                if 32 <= len(l) <= 135 and not l.endswith(",") and l.count(" ") >= 4:
                    cand_tit = l
                    break
        if not cand_tit:
            cand_tit = linhas[0][:120]

        # Reconstruir parágrafos a partir de sentenças completas
        frases = " ".join(linhas[1:35])
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", frases) if len(s.strip()) >= 25]
        blocos = []
        cur_p = []
        cur_len = 0
        for s in sents:
            cur_p.append(s)
            cur_len += len(s)
            if cur_len >= 190 or len(cur_p) >= 3:
                blocos.append(" ".join(cur_p))
                cur_p = []
                cur_len = 0
        if cur_p:
            if blocos and cur_len < 100:
                blocos[-1] = blocos[-1] + " " + " ".join(cur_p)
            else:
                blocos.append(" ".join(cur_p))

        if not blocos:
            continue

        tit_final = traduzir_pt(cand_tit) if eh_int else cand_tit
        blocos_finais = [traduzir_pt(b) for b in blocos[:14]] if eh_int else blocos[:14]
        try:
            from tools.extrator_pdf_layout_v2 import extrair_pontos_chave
            pontos = extrair_pontos_chave(blocos_finais)
        except Exception:
            pontos = []
            for blk in blocos_finais[1:3]:
                primeira = re.split(r"(?<=[.!?])\s+", blk.strip())[0]
                pontos.append(primeira if len(primeira) <= 220 else primeira[:217].rsplit(" ", 1)[0] + "...")
            if not pontos:
                pontos = [f"Cobertura de {v_nome} sobre '{tit_final[:110]}'."]

        if idx_p == 0:
            manchete_principal = tit_final
            if eh_int:
                manchete_orig = cand_tit

        if num_pag in (2, 3) and not editorial_obj:
            editorial_obj = {
                "titulo": tit_final,
                "texto": blocos_finais[:2]
            }

        if len(reportagens) < 6:
            reportagens.append({
                "caderno": f"Página {num_pag}",
                "pagina": str(num_pag),
                "autor": f"Redação {v_nome}",
                "titulo": tit_final,
                "titulo_original": cand_tit if eh_int else None,
                "texto_integral": blocos_finais,
                "pontos": pontos
            })

    nota_resumo = reportagens[0]["texto_integral"][0] if reportagens else f"Principais reportagens de {v_nome}."
    return {
        "jornal": v_nome,
        "pais": PAISES_POR_JORNAL.get(v_nome, "Brasil" if not eh_int else "Internacional"),
        "escopo": escopo,
        "total_paginas": item.get("total_paginas", 0),
        "imagem": img_rel_path,
        "site": SITES_OFICIAIS.get(v_nome, ""),
        "manchete": manchete_principal,
        "manchete_original": manchete_orig,
        "nota": nota_resumo[:240],
        "resumo_edicao": [r["texto_integral"][0] for r in reportagens[:2]] if reportagens else [nota_resumo],
        "editorial": editorial_obj,
        "reportagens": reportagens
    }


def publicar_banca_jornais(digest_resultado):
    """Gera miniaturas das capas (sem expor PDFs) e injeta o conteúdo completo dos jornais para o Modo Leitor."""
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    capas_dir = os.path.join(root_dir, "capas")
    revista_json_path = os.path.join(root_dir, "data", "revista.json")
    os.makedirs(capas_dir, exist_ok=True)

    hoje_iso = datetime.now().strftime("%Y-%m-%d")
    imagens_por_jornal = {}

    try:
        import fitz
        from PIL import Image
        tem_fitz = True
    except ImportError:
        tem_fitz = False

    for item in digest_resultado.get("itens", []):
        src = item.get("local_path")
        v_nome = item.get("veiculo", "Jornal")
        v_clean = v_nome.replace(" ", "-").replace(".", "")
        chave_capa = f"{hoje_iso}-{v_clean}.pdf"
        h = hashlib.md5(chave_capa.encode()).hexdigest()
        rel_jpg = f"capas/{h}.jpg"
        dest_jpg = os.path.join(capas_dir, f"{h}.jpg")

        if tem_fitz and src and os.path.exists(src) and not os.path.exists(dest_jpg):
            _gerar_capa_jpeg(src, dest_jpg)

        if os.path.exists(dest_jpg):
            imagens_por_jornal[v_nome] = rel_jpg

    if not os.path.exists(revista_json_path):
        return

    with open(revista_json_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    # Limpar apenas atributos legados de PDF local em notas avulsas (preservando url_pdf privado do Google Drive nas bancas)
    for d_id, d_obj in db.get("dias", {}).items():
        for n in d_obj.get("notas", []):
            n.pop("jornal_pdf_nome", None)
            if str(n.get("url_pdf") or "").lower().startswith("jornais/"):
                n.pop("url_pdf", None)

    # Se estivermos em 2026-11-08 (ou se a curadoria detalhada de 2026-11-08 estiver disponível para esta data), usamos a extração curada completa
    bloco_jornais = None
    beeper_max_ts = max((int(it.get("timestamp", 0) or 0) for it in digest_resultado.get("itens", [])), default=0)
    gemini_disponivel = bool(gemini_client.obter_api_key() and not gemini_client.todas_chaves_esgotadas())
    dia_hoje_prev = db.get("dias", {}).get(hoje_iso, {})
    jornais_prev = dia_hoje_prev.get("jornais", {})
    if (
        hoje_iso != "2026-11-08"
        and jornais_prev.get("data_edicao") == hoje_iso
        and int(jornais_prev.get("beeper_max_ts", 0) or 0) == beeper_max_ts
        and len(jornais_prev.get("manchetes", [])) >= 9
        and (not gemini_disponivel or jornais_prev.get("gerado_via_gemini"))
    ):
        bloco_jornais = jornais_prev
        log(f"Reutilizando banca de jornais já extraída hoje ({hoje_iso}, {len(jornais_prev['manchetes'])} veículos) sem reprocessar.")
    elif hoje_iso == "2026-11-08":
        try:
            from tools.curadoria_jornais_2026_11_08 import obter_jornais_2026_11_08
        except ImportError:
            from curadoria_jornais_2026_11_08 import obter_jornais_2026_11_08
        bloco_jornais = obter_jornais_2026_11_08(imagens_por_jornal)
    else:
        try:
            from tools.extrator_pdf_layout_v2 import sintetizar_edicao_completa
        except ImportError:
            try:
                from extrator_pdf_layout_v2 import sintetizar_edicao_completa
            except ImportError:
                sintetizar_edicao_completa = None

        manchetes_auto = []
        digest_sujo = False
        for item in digest_resultado.get("itens", []):
            v_nome = item.get("veiculo", "Jornal")
            img_rel = imagens_por_jornal.get(v_nome, "")
            url_pdf_item = item.get("url_pdf") or resolver_url_pdf_drive_existente(v_nome, hoje_iso, "diario")
            if url_pdf_item:
                item["url_pdf"] = url_pdf_item
            if item.get("estrutura_pronta"):
                pronta = dict(item["estrutura_pronta"])
                if img_rel:
                    pronta["imagem"] = img_rel
                if url_pdf_item:
                    pronta["url_pdf"] = url_pdf_item
                manchetes_auto.append(pronta)
                continue
            loc_pdf = item.get("local_path")
            sintetizada = None
            if sintetizar_edicao_completa and loc_pdf and os.path.exists(loc_pdf):
                try:
                    sintetizada = sintetizar_edicao_completa(
                        v_nome,
                        item.get("escopo", "nacional"),
                        loc_pdf,
                        img_rel_path=img_rel,
                        max_pages=64,
                        dados_layout_pronto=item.get("layout_v2"),
                    )
                except Exception as e_v2:
                    log(f"Aviso no extrator v2 para {v_nome}, usando fallback: {e_v2}")
            if not sintetizada:
                sintetizada = extrair_estrutura_jornal_automatica(item, img_rel)
            if url_pdf_item:
                sintetizada["url_pdf"] = url_pdf_item
            item["estrutura_pronta"] = sintetizada
            digest_sujo = True
            manchetes_auto.append(sintetizada)

        if digest_sujo:
            try:
                dig_diario = os.path.join(root_dir, "data", "beeper_digest_diario.json")
                with open(dig_diario, "w", encoding="utf-8") as fd:
                    json.dump(digest_resultado, fd, ensure_ascii=False, indent=2)
            except Exception:
                pass

        if manchetes_auto:
            leitura_auto = []
            for m in manchetes_auto:
                if m.get("reportagens"):
                    r0 = m["reportagens"][0]
                    item_leitura = {
                        "jornal": m["jornal"],
                        "pagina": r0.get("pagina", "1"),
                        "autor": r0.get("autor", f"Redação {m['jornal']}"),
                        "titulo": r0["titulo"],
                        "nota": m.get("nota", ""),
                        "texto_integral": r0.get("texto_integral", []),
                        "pontos": r0.get("pontos", [])
                    }
                    if r0.get("url"):
                        item_leitura["url"] = r0["url"]
                    leitura_auto.append(item_leitura)
            bloco_jornais = {
                "data_edicao": hoje_iso,
                "gerado_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "beeper_max_ts": beeper_max_ts,
                "gerado_via_gemini": bool(gemini_client.obter_api_key() and not gemini_client.todas_chaves_esgotadas()),
                "resumo": f"Síntese das primeiras páginas, editoriais e principais reportagens dos {len(manchetes_auto)} grandes diários nacionais e internacionais processados em {hoje_iso}. Clique em qualquer jornal para ler seus cadernos e reportagens no Modo Leitor.",
                "contraste": "Confronto analítico entre as manchetes econômicas e políticas da imprensa brasileira e a cobertura internacional traduzida na íntegra.",
                "manchetes": manchetes_auto,
                "leitura": leitura_auto[:6]
            }

    if bloco_jornais:
        for m_pub in bloco_jornais.get("manchetes", []) or []:
            _sanitizar_publicacao(m_pub)
        for item_l in bloco_jornais.get("leitura", []) or []:
            if isinstance(item_l, dict):
                if item_l.get("texto_integral"):
                    item_l["texto_integral"] = _sanitizar_paragrafos_leitor(item_l["texto_integral"])
                if item_l.get("pontos"):
                    item_l["pontos"] = _sanitizar_paragrafos_leitor(item_l["pontos"])
        bloco_jornais["destaques"] = _normalizar_destaques_jornais(
            bloco_jornais.get("destaques"),
            bloco_jornais.get("manchetes", []),
        )
        try:
            import recortar_paginas_pdf
            criados_rec, vinc_rec = recortar_paginas_pdf.gerar_recortes_para_manchetes(
                bloco_jornais.get("manchetes", []),
                bloco_jornais.get("data_edicao") or hoje_iso,
                perfil="diario",
            )
            log(f"Recortes por página no Drive: {criados_rec} criados, {vinc_rec} matérias/colunistas vinculados.")
        except Exception as e_rec:
            log(f"Aviso ao gerar recortes por página: {e_rec}")

        dias = db.setdefault("dias", {})
        for alvo_id in [hoje_iso, f"{hoje_iso}-noite"]:
            if alvo_id in dias:
                dias[alvo_id]["jornais"] = bloco_jornais

        with open(revista_json_path, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
        log(f"Conteúdo completo dos jornais injetado para leitura no Modo Leitor na edição {hoje_iso}!")


def _gerar_capa_jpeg(src_pdf, dest_jpg, max_dim=960):
    """Renderiza a primeira página real de um PDF do Beeper em JPEG RGB enxuto (<=960px, progressivo) sem expor o PDF."""
    if not src_pdf or not os.path.exists(src_pdf):
        return False
    try:
        import fitz
        from PIL import Image
        doc = fitz.open(src_pdf)
        capa_idx = 0
        if len(doc) >= 3:
            t0 = len((doc[0].get_text() or "").strip())
            t2 = len((doc[2].get_text() or "").strip())
            if t0 < 120 and t2 > 400:
                capa_idx = 2
        pix = doc[capa_idx].get_pixmap(dpi=120)
        tmp_png = dest_jpg + ".tmp.png"
        pix.save(tmp_png)
        with Image.open(tmp_png) as raw_im:
            img = raw_im.convert("RGB")
            if max(img.size) > max_dim:
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            img.save(dest_jpg, "JPEG", quality=84, optimize=True, progressive=True)
        if os.path.exists(tmp_png):
            os.remove(tmp_png)
        return os.path.exists(dest_jpg)
    except Exception as e:
        log(f"Aviso ao renderizar capa JPEG de {src_pdf}: {e}")
        return False


def publicar_revistas_semana(digest_resultado):
    """Injeta as revistas extraídas dos PDFs do Beeper em semanas[sabado_iso].revistas para leitura no Modo Leitor."""
    from datetime import timedelta
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    capas_dir = os.path.join(root_dir, "capas")
    revista_json_path = os.path.join(root_dir, "data", "revista.json")
    if not os.path.exists(revista_json_path):
        return
    os.makedirs(capas_dir, exist_ok=True)

    hoje = datetime.now().date()
    dias_ate_sabado = -1 if hoje.weekday() == 6 else (5 - hoje.weekday()) % 7
    sabado_iso = (hoje + timedelta(days=dias_ate_sabado)).strftime("%Y-%m-%d")

    try:
        from tools.extrator_pdf_layout_v2 import sintetizar_edicao_completa
    except ImportError:
        try:
            from extrator_pdf_layout_v2 import sintetizar_edicao_completa
        except ImportError:
            sintetizar_edicao_completa = None

    extraidas = []
    for item in digest_resultado.get("itens", []):
        v_nome = item.get("veiculo", "Revista")
        escopo = item.get("escopo", "nacional")
        loc_pdf = item.get("local_path")
        v_slug = re.sub(r"[^a-z0-9]+", "_", v_nome.lower()).strip("_")
        h = hashlib.md5(f"{sabado_iso}-{v_slug}.pdf".encode()).hexdigest()
        rel_jpg = f"capas/{h}.jpg"
        dest_jpg = os.path.join(root_dir, rel_jpg)
        if loc_pdf and not os.path.exists(dest_jpg) and not _gerar_capa_jpeg(loc_pdf, dest_jpg):
            rel_jpg = ""

        obj = None
        if item.get("estrutura_pronta"):
            obj = dict(item["estrutura_pronta"])
        elif sintetizar_edicao_completa and loc_pdf and os.path.exists(loc_pdf):
            try:
                obj = sintetizar_edicao_completa(
                    v_nome, escopo, loc_pdf, img_rel_path=rel_jpg, max_pages=12, dados_layout_pronto=item.get("layout_v2")
                )
            except Exception as e_v2:
                log(f"Aviso no extrator v2 para revista {v_nome}: {e_v2}")
        if not obj:
            obj = extrair_estrutura_jornal_automatica(item, rel_jpg)

        # Padronizar chave 'revista' em vez de 'jornal', garantir url_pdf do Google Drive e texto_integral + pontos
        obj["revista"] = obj.pop("jornal", v_nome) or v_nome
        if rel_jpg:
            obj["imagem"] = rel_jpg
        url_pdf_rev = item.get("url_pdf") or resolver_url_pdf_drive_existente(v_nome, sabado_iso, "semana")
        if url_pdf_rev:
            obj["url_pdf"] = url_pdf_rev
        for rep in obj.get("reportagens", []):
            ti = rep.get("texto_integral") or rep.get("texto") or []
            if ti:
                rep["texto_integral"] = _sanitizar_paragrafos_leitor(ti)
                rep.pop("texto", None)
                if not rep.get("pontos") and rep["texto_integral"]:
                    ti_limpo = rep["texto_integral"]
                    try:
                        from tools.extrator_pdf_layout_v2 import extrair_pontos_chave
                        rep["pontos"] = extrair_pontos_chave(ti_limpo)
                    except Exception:
                        alvo_pt = str(ti_limpo[1] if len(ti_limpo) > 1 else ti_limpo[0]).strip()
                        s1 = re.split(r"(?<=[.!?])\s+", alvo_pt)[0]
                        if len(ti_limpo) == 1 and len(s1) > 80:
                            rep["pontos"] = [f"Análise em detalhes: {rep.get('titulo', 'Artigo da edição')[:140]}."]
                        else:
                            rep["pontos"] = [s1 if len(s1) <= 220 else s1[:217].rsplit(" ", 1)[0] + "..."]
        _sanitizar_publicacao(obj)
        extraidas.append(obj)

    if not extraidas:
        return

    with open(revista_json_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    sem_obj = db.setdefault("semanas", {}).get(sabado_iso)
    if not sem_obj:
        # Preserva para quando tools/revista_semanal.py criar a semana
        sem_obj = db["semanas"].setdefault(sabado_iso, {"id": sabado_iso, "fim": sabado_iso, "temas": []})

    rev_prev = sem_obj.get("revistas") or {}
    # Carry-forward obrigatório das revistas essenciais e edições vigentes da semana anterior mais próxima
    mapa_prev = {}
    for sk_ant in sorted(db.get("semanas", {}).keys()):
        if sk_ant < sabado_iso:
            for p in (db["semanas"][sk_ant].get("revistas") or {}).get("publicacoes", []):
                rn = p.get("revista") or p.get("jornal")
                if rn:
                    mapa_prev[rn] = dict(p)
    for p in rev_prev.get("publicacoes", []):
        rn = p.get("revista") or p.get("jornal")
        if rn:
            mapa_prev[rn] = p
    for nova in extraidas:
        rn = nova.get("revista") or nova.get("jornal")
        if rn:
            if not nova.get("periodicidade") and PERIODICIDADE_REVISTAS.get(rn):
                nova["periodicidade"] = PERIODICIDADE_REVISTAS[rn]
            mapa_prev[rn] = nova

    # Garantir periodicidade e priorizar revistas essenciais no topo
    prioridade = {nome: idx for idx, nome in enumerate(REVISTAS_ESSENCIAIS_ORDEM)}
    pubs_ordenadas = list(mapa_prev.values())
    for p in pubs_ordenadas:
        rn = p.get("revista") or p.get("jornal")
        if rn and not p.get("periodicidade") and PERIODICIDADE_REVISTAS.get(rn):
            p["periodicidade"] = PERIODICIDADE_REVISTAS[rn]
        _sanitizar_publicacao(p)
    pubs_ordenadas.sort(key=lambda p: (prioridade.get(p.get("revista") or p.get("jornal"), 999), p.get("revista") or ""))

    sem_obj["revistas"] = {
        "data_edicao": datetime.now().strftime("%Y-%m-%d"),
        "resumo": rev_prev.get("resumo") or f"Banca semanal com {len(pubs_ordenadas)} revistas essenciais, semanais e mensais para leitura no Leitor.",
        "contraste": rev_prev.get("contraste") or "Cruzamento plural das revistas brasileiras e internacionais.",
        "publicacoes": pubs_ordenadas
    }
    try:
        import recortar_paginas_pdf
        criados_rec, vinc_rec = recortar_paginas_pdf.gerar_recortes_para_manchetes(
            sem_obj["revistas"]["publicacoes"],
            sem_obj["revistas"]["data_edicao"],
            perfil="semana",
        )
        log(f"Recortes semanais por página no Drive: {criados_rec} criados, {vinc_rec} matérias vinculadas.")
    except Exception as e_rec:
        log(f"Aviso ao gerar recortes semanais por página: {e_rec}")

    with open(revista_json_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    log(f"Revistas da semana ({sabado_iso}) atualizadas com {len(extraidas)} publicações via Beeper PDFs!")


def processar_perfil(perfil_nome="diario", auto_download=True, max_pages_per_doc=15):
    """Executa a varredura, download e extração das publicações prioritárias do perfil selecionado."""
    cfg = PERFIS_CONFIG.get(perfil_nome)
    if not cfg:
        log(f"Perfil '{perfil_nome}' não encontrado. Opções válidas: diario, semana, cultura")
        return None

    output_dir = os.path.join(os.path.dirname(__file__), "..", "data")
    os.makedirs(output_dir, exist_ok=True)
    digest_path = os.path.join(output_dir, f"beeper_digest_{perfil_nome}.json")

    # Salvaguarda para execução em nuvem (GitHub Actions), onde o Beeper Desktop local não existe
    hoje_iso = datetime.now().strftime("%Y-%m-%d")
    if not os.path.exists(DB_PATH):
        log("Beeper Desktop local não detectado neste ambiente (execução em nuvem). Verificando digest do dia.")
        if perfil_nome == "diario":
            if os.path.exists(digest_path):
                try:
                    with open(digest_path, "r", encoding="utf-8") as f:
                        existente = json.load(f)
                    data_dig = existente.get("data_edicao") or str(existente.get("data_processamento", ""))[:10]
                    if data_dig == hoje_iso:
                        publicar_banca_jornais(existente)
                    else:
                        log(f"Digest existente é de {data_dig} (diferente de {hoje_iso}); ignorando digest antigo.")
                except Exception as e:
                    log(f"Aviso ao reutilizar digest existente: {e}")
        return digest_path

    log(f"Iniciando processamento do perfil '{perfil_nome.upper()}'...")
    lim_pubs = 1500 if perfil_nome == "semana" else 250
    all_pubs = list_publications(limit=lim_pubs)

    # Cache keyed por (arquivo NFC, timestamp) para nunca colidir nomes recorrentes como 'FT Asia.pdf'
    import unicodedata as _ud
    cache_ocr = {}
    if os.path.exists(digest_path):
        try:
            with open(digest_path, "r", encoding="utf-8") as f:
                ant = json.load(f)
            for it_ant in ant.get("itens", []):
                arq_k = _ud.normalize("NFC", str(it_ant.get("arquivo", "")))
                ts_k = int(it_ant.get("timestamp", 0) or 0)
                if arq_k and ts_k and (it_ant.get("layout_v2") or it_ant.get("conteudo")):
                    cache_ocr[(arq_k, ts_k)] = it_ant
        except Exception:
            pass

    try:
        from tools.extrator_pdf_layout_v2 import extrair_layout_pdf_v2
    except ImportError:
        try:
            from extrator_pdf_layout_v2 import extrair_layout_pdf_v2
        except ImportError:
            extrair_layout_pdf_v2 = None

    resultado = {
        "perfil": perfil_nome,
        "data_edicao": hoje_iso,
        "data_processamento": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "itens": []
    }

    for escopo, veiculos in cfg.items():
        for nome_veiculo, kws in veiculos:
            import unicodedata
            candidatos = []
            for pub in all_pubs:
                fn_lower = unicodedata.normalize("NFC", pub["arquivo"].lower())
                if perfil_nome == "diario" and any(exc in fn_lower for exc in EXCLUSOES_DIARIO):
                    continue
                if any(kw in fn_lower for kw in kws):
                    candidatos.append(pub)

            if not candidatos:
                if nome_veiculo == "Le Monde":
                    log("  -> Le Monde (internacional): Obtendo edição contemporânea via Le Monde International RSS...")
                    lm_obj = obter_edicao_lemonde_rss()
                    if lm_obj:
                        resultado["itens"].append({
                            "veiculo": "Le Monde",
                            "escopo": "internacional",
                            "arquivo": "Le Monde - RSS Digital",
                            "data_msg": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "local_path": None,
                            "metodo": "rss_lemonde_diplomatie",
                            "total_paginas": 32,
                            "paginas_lidas": 5,
                            "conteudo": [],
                            "estrutura_pronta": lm_obj
                        })
                        log("     Le Monde integrado com sucesso (5 reportagens traduzidas na íntegra).")
                        continue
                log(f"  [!] {nome_veiculo} ({escopo}): Nenhuma edição recente encontrada no Beeper.")
                continue

            # Prioriza SEMPRE a edição mais recente por data; no mesmo dia favorece arquivos já baixados e menores (<=35MB)
            candidatos.sort(
                key=lambda x: (
                    x["data_msg"][:10],
                    1 if x.get("baixado") else 0,
                    1 if float(x.get("tamanho_mb", 0) or 0) <= 35.0 else 0,
                    x["timestamp"],
                ),
                reverse=True,
            )

            top = None
            caminho_local = None
            for cand in candidatos[:5]:
                p_cand = cand.get("local_path")
                if p_cand and os.path.exists(p_cand):
                    top = cand
                    caminho_local = p_cand
                    break
                if auto_download:
                    log(f"  -> {nome_veiculo} ({escopo}): '{cand['arquivo']}' ({cand['data_msg']}, {cand['tamanho_mb']} MB)")
                    try:
                        caminho_local = download_file(cand["src_url"])
                        if caminho_local and os.path.exists(caminho_local):
                            top = cand
                            log(f"     Baixado com sucesso em: {caminho_local}")
                            break
                    except Exception as e:
                        log(f"     Erro ao baixar {cand['arquivo']}: {e}; tentando próximo candidato...")
            if not top or not caminho_local:
                log(f"  [!] {nome_veiculo} ({escopo}): Falha ao obter PDF válido entre {len(candidatos)} candidato(s).")
                continue
            if top.get("local_path"):
                log(f"  -> {nome_veiculo} ({escopo}): '{top['arquivo']}' ({top['data_msg']})")

            arq_drive = _arquivar_pdf_drive(nome_veiculo, caminho_local, perfil_nome, top.get("data_msg", ""))
            url_pdf_drive = None
            if arq_drive:
                url_pdf_drive = obter_url_pdf_drive(arq_drive, aguardar_s=6)
                log(f"     PDF arquivado no Meu Drive: {os.path.basename(arq_drive)} ({'link Drive OK' if url_pdf_drive else 'sincronizando ID'})")

            # Reaproveitar extração apenas quando arquivo E timestamp da mensagem forem idênticos e páginas suficientes
            chave_cache = (_ud.normalize("NFC", str(top["arquivo"])), int(top.get("timestamp", 0) or 0))
            cached = cache_ocr.get(chave_cache)
            if cached and cached.get("paginas_lidas", 0) >= 12:
                cached["local_path"] = caminho_local
                cached["timestamp"] = int(top.get("timestamp", 0) or 0)
                cached["data_msg"] = top["data_msg"]
                if url_pdf_drive:
                    cached["url_pdf"] = url_pdf_drive
                resultado["itens"].append(cached)
                log(f"     Reaproveitado do cache local ({cached['paginas_lidas']} págs via {cached.get('metodo')}).")
                continue

            log(f"     Extraindo layout multi-caderno (até {max_pages_per_doc} páginas)...")
            try:
                if extrair_layout_pdf_v2:
                    dados_l = extrair_layout_pdf_v2(caminho_local, max_pages=max_pages_per_doc, escopo=escopo)
                    pags_l = dados_l.get("paginas", [])
                    resultado["itens"].append({
                        "veiculo": nome_veiculo,
                        "escopo": escopo,
                        "arquivo": top["arquivo"],
                        "data_msg": top["data_msg"],
                        "timestamp": top.get("timestamp", 0),
                        "local_path": caminho_local,
                        "url_pdf": url_pdf_drive,
                        "metodo": dados_l.get("metodo"),
                        "total_paginas": dados_l.get("total_paginas", 0),
                        "paginas_lidas": len(pags_l),
                        "conteudo": [],
                        "layout_v2": dados_l,
                    })
                    log(f"     Layout extraído em passe único via {dados_l.get('metodo')} ({len(pags_l)} págs).")
                else:
                    dados_extracao = extract_text_from_pdf(caminho_local, max_pages=max_pages_per_doc, escopo=escopo)
                    resultado["itens"].append({
                        "veiculo": nome_veiculo,
                        "escopo": escopo,
                        "arquivo": top["arquivo"],
                        "data_msg": top["data_msg"],
                        "timestamp": top.get("timestamp", 0),
                        "local_path": caminho_local,
                        "metodo": dados_extracao["metodo"],
                        "total_paginas": dados_extracao["total_paginas"],
                        "paginas_lidas": dados_extracao["paginas_lidas"],
                        "conteudo": dados_extracao["conteudo"]
                    })
                    log(f"     Extraído com sucesso via {dados_extracao['metodo']} ({dados_extracao['paginas_lidas']} págs).")
            except Exception as e:
                log(f"     Erro ao extrair texto de {caminho_local}: {e}")

    with open(digest_path, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    log(f"Digest consolidado salvo em: {digest_path} ({len(resultado['itens'])} veículos processados).")

    if perfil_nome == "diario":
        try:
            publicar_banca_jornais(resultado)
        except Exception as e:
            log(f"Aviso ao publicar jornais no revista.json: {e}")
    elif perfil_nome == "semana":
        try:
            publicar_revistas_semana(resultado)
        except Exception as e:
            log(f"Aviso ao publicar revistas semanais no revista.json: {e}")

    if perfil_nome in ("diario", "semana"):
        try:
            try:
                from tools.sincronizar_pdfs_privados import main as sincronizar_pdfs_privados
            except ImportError:
                from sincronizar_pdfs_privados import main as sincronizar_pdfs_privados
            sincronizar_pdfs_privados()
        except Exception as e:
            log(f"Aviso ao sincronizar PDFs privados para o Leitor: {e}")

    return digest_path


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Processador de Jornais e Revistas via Beeper")
    parser.add_argument("--list", nargs="?", const="nacional", default=None, choices=["nacional", "internacional", "revistas", "all"],
                        help="Lista as publicações de um canal específico (default: nacional)")
    parser.add_argument("--download", type=str, help="Nome do arquivo ou trecho do nome para baixar")
    parser.add_argument("--extract", type=str, help="Caminho local do arquivo ou trecho do nome para extrair")
    parser.add_argument("--pages", type=int, default=64, help="Número máximo de páginas para extrair por publicação")
    parser.add_argument("--perfil", choices=["diario", "semana", "cultura"],
                        help="Executa a rotina de priorização automática para um dos 3 perfis")
    args = parser.parse_args()

    if args.perfil:
        processar_perfil(args.perfil, auto_download=True, max_pages_per_doc=args.pages)
        return

    if args.list:
        channels = ["nacional", "internacional", "revistas"] if args.list == "all" else [args.list]
        for ch in channels:
            print(f"\n=======================================================")
            print(f" CANAL: {ch.upper()}")
            print(f"=======================================================")
            pubs = list_publications(ch, limit=25)
            for p in pubs:
                status = f"✅ BAIXADO ({p['tamanho_mb']} MB)" if p['baixado'] else f"⏳ PENDENTE ({p['tamanho_mb']} MB)"
                print(f"[{p['data_msg']}] {p['arquivo'][:42]:<43} | {status}")

    if args.download:
        termo = args.download.lower()
        pubs = list_publications(limit=100)
        candidatos = [p for p in pubs if termo in p["arquivo"].lower()]
        if not candidatos:
            print(f"Nenhuma publicação encontrada correspondente a '{args.download}'.")
            return

        cand = candidatos[0]
        print(f"\nIniciando download de '{cand['arquivo']}' ({cand['tamanho_mb']} MB)...")
        if cand["baixado"]:
            print(f"Arquivo já baixado em: {cand['local_path']}")
        else:
            caminho = download_file(cand["src_url"])
            print(f"Download concluído com sucesso: {caminho}")

    if args.extract:
        termo = args.extract.lower()
        pubs = list_publications(limit=100)
        candidatos = [p for p in pubs if termo in p["arquivo"].lower() and p["baixado"]]

        target_path = None
        if os.path.exists(args.extract):
            target_path = args.extract
        elif candidatos:
            target_path = candidatos[0]["local_path"]
        else:
            print(f"Arquivo '{args.extract}' não encontrado baixado no disco.")
            return

        print(f"\nExtraindo texto de '{target_path}' (até {args.pages} páginas)...")
        dados = extract_text_from_pdf(target_path, max_pages=args.pages)
        print(f"Método utilizado: {dados['metodo']} | Total de páginas no documento: {dados['total_paginas']}")
        for p in dados["conteudo"]:
            print(f"\n--- PÁGINA {p['pagina']} ---")
            lines = [l.strip() for l in p["texto"].split("\n") if l.strip()]
            for l in lines[:15]:
                print(f"  {l}")
            if len(lines) > 15:
                print(f"  ... (+ {len(lines) - 15} linhas)")


if __name__ == "__main__":
    main()
