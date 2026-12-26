#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/radar_agenda_rio.py
-------------------------
Motor de curadoria, coleta ao vivo e normalização da Agenda Cultural do Rio (Radar Cultural).

Regras consolidadas:
1. Fontes ampliadas (erudita, exposições, livros, cinemas, casas de show e espaços culturais).
   - Caixa Cultural via Bilheteria Digital (leitura indireta, porque o site oficial bloqueia leitura).
   - CCBB seguindo páginas individuais de cada evento para capturar horários reais.
   - Sem contornar bloqueios/CAPTCHA: se uma fonte bloquear (403/429/timeout), recorre a
     agregadores abertos (Songkick, Sympla, Bilheteria Digital, Agenda Cultural do Rio),
     marca `leitura_indireta=True` e registra na lista `fontes_bloqueadas` da rodada.
2. Afinidade baixa não corta mais: eventos com data e local confirmados entram com afinidade 1 ou 2
   e justificativa explícita em `porque`. Só ficam de fora:
   (a) lista `evitar` do perfil, (b) marcados como `"nao"` pelo leitor, (c) descartados nas `notas`.
3. Meta por fim de semana: >= 15 itens de sexta a domingo com prioridade para Grande Tijuca,
   Zona Sul e Centro. Se ficar abaixo de 15, explica o motivo no resumo da rodada.
4. Tipo `erudita` (Música e arte erudita): afinidade padrão 3; datas só confirmadas se vierem de
   página oficial ou página de venda/bilheteria (se vier só de jornal/agregador editorial, entra
   com `data_confirmada=False` e `"a confirmar"`).
5. Regra "um cartão por evento e local": programa em sequência no mesmo lugar (ciclo, mostra,
   festival ou noite com várias bandas na mesma casa) fica em 1 cartão; locais diferentes ou shows
   sem relação em noites diferentes ficam em cartões separados. Agrupamentos antigos são
   desmembrados migrando as marcações de `retorno` para o novo ID.
6. Coordenadas de locais conhecidas e enriquecimento via Nominatim OpenStreetMap para novos
   locais registrados no Diário das Idas (`agenda.locais`).
"""

import datetime
import hashlib
import html as _html_lib
import json
import os
import re
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

SSL_CTX = ssl._create_unverified_context()

HEADERS_API = {
    "User-Agent": "FaixaOcultaBot/1.0 (contact@faixaoculta.com)",
    "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
}

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

def _url_audio_rebel_proximo_mes():
    hoje = datetime.date.today()
    ano = hoje.year + (1 if hoje.month == 12 else 0)
    mes = 1 if hoje.month == 12 else hoje.month + 1
    return f"https://audiorebel.com.br/agenda/?data={ano}{mes:02d}"


# Cada tupla: (nome, url, bairro, regiao, tipo, origem_data, modo_leitura)
# modo_leitura: "direto" | "ccbb_detalhe" | "bilheteria_indireta" | "sala_cecilia_detalhe" | "osb_elementor" | "estacao_detalhe" | "wp_tribe_events" | "rss_eventos" | "artrio_agenda" | "fgv_arte"
FONTES_RADAR_RIO = [
    # --- Música e arte erudita ---
    ("Sala Cecília Meireles", "https://salaceciliameireles.rj.gov.br/programacao/", "Lapa", "centro", "erudita", "oficial", "sala_cecilia_detalhe"),
    ("Cidade das Artes", "https://cidadedasartes.rio/", "Barra da Tijuca", "rio", "erudita", "oficial", "direto"),
    ("Theatro Municipal", "https://theatromunicipal.rj.gov.br/programacao/", "Centro", "centro", "erudita", "oficial", "direto"),
    ("Orquestra Sinfônica Brasileira (OSB)", "https://www.osb.com.br/programacao/", "Centro", "centro", "erudita", "oficial", "osb_elementor"),
    ("Petrobras Sinfônica", "https://petrobrasinfonica.com.br/", "Centro", "centro", "erudita", "oficial", "direto"),
    ("Escola de Música da UFRJ", "https://musica.ufrj.br/", "Lapa", "centro", "erudita", "oficial", "direto"),
    ("Fundação Eva Klabin", "https://evaklabin.org.br/programacao/", "Lagoa", "zona-sul", "erudita", "oficial", "direto"),
    ("Casa de Rui Barbosa", "https://www.gov.br/casaruibarbosa/pt-br/atuacao/eventos", "Botafogo", "zona-sul", "erudita", "oficial", "direto"),
    ("Música no Museu / Igrejas", "https://www.musicanomuseu.com.br/", "Centro", "centro", "erudita", "oficial", "direto"),

    # --- CCBB (página de cada evento para horários) e Caixa Cultural (via Bilheteria Digital) ---
    ("CCBB Rio", "https://ccbb.com.br/rio-de-janeiro/programacao/", "Centro", "centro", "artes", "oficial", "ccbb_detalhe"),
    ("Caixa Cultural Rio", "https://www.bilheteriadigital.com/busca?q=caixa+cultural+rio", "Centro", "centro", "artes", "venda", "bilheteria_indireta"),

    # --- Exposições ---
    ("Paço Imperial", "https://www.amigosdopacoimperial.org.br/", "Centro", "centro", "artes", "oficial", "direto"),
    ("Casa França-Brasil", "https://www.casafrancabrasil.rj.gov.br/", "Centro", "centro", "artes", "oficial", "direto"),
    ("Oi Futuro", "https://oifuturo.org.br/programacao/", "Flamengo", "zona-sul", "artes", "oficial", "direto"),
    ("Parque Lage (EAV)", "https://eavparquelage.rj.gov.br/programacao/", "Jardim Botânico", "zona-sul", "artes", "oficial", "direto"),
    ("MAR — Museu de Arte do Rio", "https://museudeartedorio.org.br/programacao/", "Praça Mauá", "centro", "artes", "oficial", "direto"),
    ("MAM Rio", "https://mam.rio/programacao/", "Flamengo", "zona-sul", "artes", "oficial", "direto"),
    ("Casa de Cultura Laura Alvim", "https://www.funarj.rj.gov.br/casa-de-cultura-laura-alvim", "Ipanema", "zona-sul", "artes", "oficial", "direto"),
    ("FGV Arte", "https://arte.fgv.br/agenda/exposicoes", "Botafogo", "zona-sul", "artes", "oficial", "fgv_arte"),
    ("ArtRio", "https://artrio.com/agenda-cultural/", "Centro / Marina da Glória", "zona-sul", "artes", "oficial", "artrio_agenda"),
    ("ArteQueAcontece Rio", "https://artequeacontece.com.br/wp-json/wp/v2/tribe_events?tribe_events_cat=4795&per_page=20", "Rio de Janeiro", "rio", "artes", "jornal", "wp_tribe_events"),

    # --- Livros, teatro e eventos independentes ---
    ("Sympla Rio Teatro", "https://www.sympla.com.br/eventos/rio-de-janeiro-rj/teatro-espetaculo", "Rio de Janeiro", "rio", "teatro", "venda", "direto"),
    ("Feirinha Literária da Santa Rita", "https://www.instagram.com/feirinhaliterariasantarita/", "Centro", "centro", "livros", "oficial", "direto"),
    ("Livraria da Travessa", "https://www.travessa.com.br/eventos", "Ipanema / Botafogo", "zona-sul", "livros", "oficial", "direto"),
    ("Livraria Argumento", "https://www.livrariaargumento.com.br/", "Leblon", "zona-sul", "livros", "oficial", "direto"),
    ("Blooks Livraria", "https://www.blooks.com.br/eventos/", "Botafogo", "zona-sul", "livros", "oficial", "direto"),

    # --- Casas de show e cinemas ---
    ("Teatro Rival Petrobras", "https://www.teatrorival.com.br/programacao/", "Cinelândia", "centro", "musica", "oficial", "direto"),
    ("Garage Grindhouse", "https://www.instagram.com/garagegrindhouse/", "Praça da Bandeira", "tijuca", "musica", "oficial", "direto"),
    ("Blue Note Rio", "https://bluenoterio.com.br/shows/", "Copacabana", "zona-sul", "musica", "oficial", "direto"),
    ("Circo Voador", "https://www.circovoador.com.br/", "Lapa", "centro", "musica", "oficial", "direto"),
    ("Audio Rebel", "https://audiorebel.com.br/agenda/", "Botafogo", "zona-sul", "musica", "oficial", "direto"),
    ("Audio Rebel (próximo mês)", _url_audio_rebel_proximo_mes(), "Botafogo", "zona-sul", "musica", "oficial", "direto"),
    ("Saloon 79", "https://www.instagram.com/saloon79/", "Botafogo", "zona-sul", "musica", "oficial", "direto"),
    ("Estúdio Hanoi", "https://www.instagram.com/estudiohanoi/", "Botafogo", "zona-sul", "musica", "oficial", "direto"),
    ("Bar Bukowski", "https://www.barbukowski.com.br/", "Botafogo", "zona-sul", "musica", "oficial", "direto"),
    ("Sesc RJ Programação", "https://www.sescrio.org.br/programacao/", "Tijuca / Zona Sul / Centro", "tijuca", "outros", "oficial", "direto"),
    ("Sesc RJ Música (RSS)", "https://www.sescrio.org.br/programacao/musica/?feed=rss2", "Tijuca / Zona Sul / Centro", "tijuca", "musica", "oficial", "rss_eventos"),
    ("Sesc RJ Artes Visuais (RSS)", "https://www.sescrio.org.br/programacao/artes-visuais/?feed=rss2", "Tijuca / Zona Sul / Centro", "tijuca", "artes", "oficial", "rss_eventos"),
    ("Sesc RJ Literatura (RSS)", "https://www.sescrio.org.br/programacao/literatura/?feed=rss2", "Tijuca / Zona Sul / Centro", "tijuca", "livros", "oficial", "rss_eventos"),
    ("Estação Net Cinema", "https://www.grupoestacao.com.br/", "Botafogo / Gávea", "zona-sul", "cinema", "oficial", "estacao_detalhe"),
    ("Kinoplex Rio", "https://www.kinoplex.com.br/cinemas", "Tijuca / Zona Sul / Centro", "tijuca", "cinema", "oficial", "direto"),
]

# Agregadores abertos consultados apenas como fallback quando uma fonte direta bloqueia
AGREGADORES_ABERTOS = [
    ("Songkick Rio", "https://www.songkick.com/metro-areas/27232-brazil-rio-de-janeiro", "musica", "venda"),
    ("Agenda Cultural do Rio", "https://visit.rio/en/events/", "outros", "jornal"),
    ("Bilheteria Digital Rio", "https://www.bilheteriadigital.com/rio-de-janeiro", "musica", "venda"),
]

# Base de coordenadas para o mapa do Diário das Idas (agenda.locais)
LOCAIS_CONHECIDOS_RIO = {
    "audio rebel": {"lat": -22.9532, "lng": -43.1887, "endereco": "Rua Visconde de Silva, 55, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "saloon 79": {"lat": -22.9522, "lng": -43.1859, "endereco": "Rua Pinheiro Guimarães, 79, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "estudio hanoi": {"lat": -22.9502, "lng": -43.1843, "endereco": "Rua Paulo Barreto, 25, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "garage grindhouse": {"lat": -22.9122, "lng": -43.2143, "endereco": "Rua Ceará, 154, Praça da Bandeira, Rio de Janeiro", "fonte": "cadastro faixas"},
    "circo voador": {"lat": -22.9130, "lng": -43.1795, "endereco": "Rua dos Arcos, s/n, Lapa, Rio de Janeiro", "fonte": "cadastro faixas"},
    "fundicao progresso": {"lat": -22.9133, "lng": -43.1792, "endereco": "Rua dos Arcos, 24, Lapa, Rio de Janeiro", "fonte": "cadastro faixas"},
    "bar bukowski": {"lat": -22.9554, "lng": -43.1921, "endereco": "Rua Álvaro Ramos, 270, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "teatro rival": {"lat": -22.9102, "lng": -43.1763, "endereco": "Rua Álvaro Alvim, 33, Cinelândia, Rio de Janeiro", "fonte": "cadastro faixas"},
    "teatro rival petrobras": {"lat": -22.9102, "lng": -43.1763, "endereco": "Rua Álvaro Alvim, 33, Cinelândia, Rio de Janeiro", "fonte": "cadastro faixas"},
    "blue note rio": {"lat": -22.9718, "lng": -43.1830, "endereco": "Av. Atlântica, 1910, Copacabana, Rio de Janeiro", "fonte": "cadastro faixas"},
    "sala cecilia meireles": {"lat": -22.9138, "lng": -43.1782, "endereco": "Largo da Lapa, 47, Lapa, Rio de Janeiro", "fonte": "cadastro faixas"},
    "theatro municipal": {"lat": -22.9090, "lng": -43.1765, "endereco": "Praça Floriano, s/n, Cinelândia, Rio de Janeiro", "fonte": "cadastro faixas"},
    "cidade das artes": {"lat": -22.9987, "lng": -43.3657, "endereco": "Av. das Américas, 5300, Barra da Tijuca, Rio de Janeiro", "fonte": "cadastro faixas"},
    "ccbb rio": {"lat": -22.9009, "lng": -43.1765, "endereco": "Rua Primeiro de Março, 66, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "caixa cultural rio": {"lat": -22.9096, "lng": -43.1788, "endereco": "Av. Almirante Barroso, 25, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "paco imperial": {"lat": -22.9035, "lng": -43.1743, "endereco": "Praça XV de Novembro, 48, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "casa franca brasil": {"lat": -22.9005, "lng": -43.1757, "endereco": "Rua Visconde de Itaboraí, 78, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "casa franca-brasil": {"lat": -22.9005, "lng": -43.1757, "endereco": "Rua Visconde de Itaboraí, 78, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "oi futuro": {"lat": -22.9310, "lng": -43.1764, "endereco": "Rua Dois de Dezembro, 63, Flamengo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "parque lage": {"lat": -22.9600, "lng": -43.2116, "endereco": "Rua Jardim Botânico, 414, Jardim Botânico, Rio de Janeiro", "fonte": "cadastro faixas"},
    "mar": {"lat": -22.8963, "lng": -43.1818, "endereco": "Praça Mauá, 5, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "museu de arte do rio": {"lat": -22.8963, "lng": -43.1818, "endereco": "Praça Mauá, 5, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "mam rio": {"lat": -22.9139, "lng": -43.1718, "endereco": "Av. Infante Dom Henrique, 85, Flamengo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "casa de cultura laura alvim": {"lat": -22.9866, "lng": -43.2007, "endereco": "Av. Vieira Souto, 176, Ipanema, Rio de Janeiro", "fonte": "cadastro faixas"},
    "fundacao eva klabin": {"lat": -22.9748, "lng": -43.1984, "endereco": "Av. Epitácio Pessoa, 2480, Lagoa, Rio de Janeiro", "fonte": "cadastro faixas"},
    "casa de rui barbosa": {"lat": -22.9495, "lng": -43.1869, "endereco": "Rua São Clemente, 134, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "escola de musica da ufrj": {"lat": -22.9136, "lng": -43.1780, "endereco": "Rua do Passeio, 98, Lapa, Rio de Janeiro", "fonte": "cadastro faixas"},
    "ims rio": {"lat": -22.9817, "lng": -43.2323, "endereco": "Rua Marquês de São Vicente, 476, Gávea, Rio de Janeiro", "fonte": "cadastro faixas"},
    "ims moreira salles rio": {"lat": -22.9817, "lng": -43.2323, "endereco": "Rua Marquês de São Vicente, 476, Gávea, Rio de Janeiro", "fonte": "cadastro faixas"},
    "estacao net botafogo": {"lat": -22.9482, "lng": -43.1823, "endereco": "Rua Voluntários da Pátria, 88, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "estacao net rio": {"lat": -22.9482, "lng": -43.1823, "endereco": "Rua Voluntários da Pátria, 35, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "estacao net gavea": {"lat": -22.9756, "lng": -43.2286, "endereco": "Rua Marquês de São Vicente, 52, Gávea, Rio de Janeiro", "fonte": "cadastro faixas"},
    "estacao net cinema": {"lat": -22.9482, "lng": -43.1823, "endereco": "Rua Voluntários da Pátria, 88, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "cine odeon": {"lat": -22.9108, "lng": -43.1763, "endereco": "Praça Floriano, 7, Cinelândia, Rio de Janeiro", "fonte": "cadastro faixas"},
    "kinoplex tijuca": {"lat": -22.9222, "lng": -43.2356, "endereco": "Av. Maracanã, 987, Tijuca, Rio de Janeiro", "fonte": "cadastro faixas"},
    "kinoplex sao luiz": {"lat": -22.9317, "lng": -43.1774, "endereco": "Rua do Catete, 311, Largo do Machado, Rio de Janeiro", "fonte": "cadastro faixas"},
    "kinoplex leblon": {"lat": -22.9822, "lng": -43.2175, "endereco": "Av. Afrânio de Melo Franco, 290, Leblon, Rio de Janeiro", "fonte": "cadastro faixas"},
    "sesc tijuca": {"lat": -22.9277, "lng": -43.2352, "endereco": "Rua Barão de Mesquita, 539, Tijuca, Rio de Janeiro", "fonte": "cadastro faixas"},
    "sesc copacabana": {"lat": -22.9679, "lng": -43.1835, "endereco": "Rua Domingos Ferreira, 160, Copacabana, Rio de Janeiro", "fonte": "cadastro faixas"},
    "sesc ginastico": {"lat": -22.9073, "lng": -43.1766, "endereco": "Av. Graça Aranha, 187, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "livraria da travessa": {"lat": -22.9845, "lng": -43.2045, "endereco": "Rua Visconde de Pirajá, 572, Ipanema, Rio de Janeiro", "fonte": "cadastro faixas"},
    "livraria argumento": {"lat": -22.9846, "lng": -43.2244, "endereco": "Rua Dias Ferreira, 417, Leblon, Rio de Janeiro", "fonte": "cadastro faixas"},
    "blooks livraria": {"lat": -22.9445, "lng": -43.1806, "endereco": "Praia de Botafogo, 316, Botafogo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "feirinha literaria da santa rita": {"lat": -22.9001, "lng": -43.1806, "endereco": "Largo de Santa Rita, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "mosteiro de sao bento": {"lat": -22.8965, "lng": -43.1779, "endereco": "Rua Dom Gerardo, 68, Centro, Rio de Janeiro", "fonte": "cadastro faixas"},
    "vivo rio": {"lat": -22.9144, "lng": -43.1720, "endereco": "Av. Infante Dom Henrique, 85, Flamengo, Rio de Janeiro", "fonte": "cadastro faixas"},
    "imperator": {"lat": -22.9025, "lng": -43.2775, "endereco": "Rua Dias da Cruz, 170, Méier, Rio de Janeiro", "fonte": "cadastro faixas"},
    "marina da gloria": {"lat": -22.9206, "lng": -43.1695, "endereco": "Av. Infante Dom Henrique, s/n, Glória, Rio de Janeiro", "fonte": "cadastro faixas"},
}


def norm_texto(txt):
    s = unicodedata.normalize("NFD", str(txt or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def norm_regiao(reg, bairro="", local=""):
    r = str(reg or "").strip().lower().replace("_", "-")
    mapa = {
        "zona-sul": "zona-sul",
        "zonasul": "zona-sul",
        "tijuca": "tijuca",
        "grande-tijuca": "tijuca",
        "centro": "centro",
        "rio": "rio",
        "estado-rj": "estado-rj",
        "sp": "sp",
    }
    if r in mapa:
        return mapa[r]
    t = norm_texto(f"{bairro} {local}")
    if any(k in t for k in ("tijuca", "vila isabel", "grajau", "maracana", "andarai", "praca da bandeira")):
        return "tijuca"
    if any(k in t for k in ("botafogo", "copacabana", "ipanema", "leblon", "gavea", "flamengo", "lagoa", "catete", "laranjeiras", "jardim botanico", "humaita", "urca")):
        return "zona-sul"
    if any(k in t for k in ("centro", "lapa", "cinelandia", "praca maua", "saude", "gamboa", "santa teresa", "gloria")):
        return "centro"
    return "rio"


def slug_id(prefixo, texto):
    h = hashlib.md5(norm_texto(texto).encode("utf-8")).hexdigest()[:8]
    base = re.sub(r"[^a-z0-9]+", "-", norm_texto(texto)).strip("-")[:32]
    return f"{prefixo}-{base}-{h}" if base else f"{prefixo}-{h}"


def http_get_status(url, timeout=10):
    """Faz GET retornando (status, html_ou_erro). Nunca tenta burlar bloqueio/CAPTCHA."""
    req = urllib.request.Request(url, headers=HEADERS_WEB)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            raw = resp.read()
            if raw[:2] == b"\x1f\x8b" or "gzip" in str(resp.headers.get("Content-Encoding", "")).lower():
                import gzip
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            try:
                html = raw.decode("utf-8")
            except Exception:
                html = raw.decode("latin-1", errors="replace")
            status = getattr(resp, "status", 200)
            if status in (403, 429, 503):
                return status, "bloqueio anti-bot/CAPTCHA"
            low = html.lower()
            gate_markers = (
                "cf-browser-verification",
                "just a moment",
                "attention required! | cloudflare",
                "enable javascript and cookies to continue",
            )
            if any(m in low for m in gate_markers):
                return 403, "bloqueio anti-bot/CAPTCHA"
            if len(raw) < 15000 and ("g-recaptcha" in low or "hcaptcha" in low):
                return 403, "bloqueio anti-bot/CAPTCHA"
            return status, html
    except urllib.error.HTTPError as e:
        return e.code, f"HTTP {e.code}"
    except Exception as e:
        return 0, str(e)[:120]


MESES_PT = {
    "janeiro": 1, "jan": 1, "fevereiro": 2, "fev": 2, "marco": 3, "mar": 3,
    "abril": 4, "abr": 4, "maio": 5, "mai": 5, "junho": 6, "jun": 6,
    "julho": 7, "jul": 7, "agosto": 8, "ago": 8, "setembro": 9, "set": 9,
    "outubro": 10, "out": 10, "novembro": 11, "nov": 11, "dezembro": 12, "dez": 12,
}

MESES_PT_EN_ABBR = {
    "jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
    "mai": 5, "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8,
    "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11, "dez": 12, "dec": 12,
}

_ARTRIO_NAO_RIO_TOKENS = (
    "sao paulo", "porto alegre", "ibere", "pinakotheke sao paulo",
    "luisa strina", "almeida dale", "almeida & dale", "fortes d aloia",
    "fortes daloia", "brasilia", "belo horizonte", "salvador", "curitiba",
    "recife", "tomie ohtake", "lasar segall", "barra funda", "jardins sp",
    "vitoria", "florianopolis", "fortaleza", "goiania", "campinas",
)

CIDADES_FORA_RJ = (
    "ribeirao preto", "mossoro", "sao paulo", "campinas", "belo horizonte",
    "brasilia", "salvador", "curitiba", "porto alegre", "florianopolis",
    "fortaleza", "recife", "goiania", "manaus", "belem", "vitoria",
    "uberlandia", "sorocaba", "santos", "london", "new york", "paris",
)


def _limpar_soup_navegacao(soup):
    for tag in soup.find_all(["nav", "header", "footer", "aside", "form", "script", "style", "noscript"]):
        tag.decompose()
    return soup


def _titulo_eh_lixo(titulo, href=""):
    t = norm_texto(titulo)
    if len(t) < 6 or len(re.findall(r"[a-z]{2,}", t)) < 2:
        return True
    if href and any(q in href.lower() for q in ("?cartaz=", "?filtro=", "?filter=", "javascript:", "#")):
        if "?" in href and any(q in href.lower() for q in ("cartaz=", "filtro=", "filter=")):
            return True
    lixo_exato = {
        "em cartaz", "visita mediada", "saiba mais", "ver todos", "programacao",
        "programacao completa", "comprar ingresso", "ingressos", "menu", "home",
        "proxima pagina", "pagina anterior", "leia mais", "todos os eventos",
    }
    if t in lixo_exato:
        return True
    # Títulos iniciados por "Horário:" / "Local:" / "Quarta a domingo" ou que são apenas datas/horários
    if re.match(r"^(horario|local|data|entrada|quarta a domingo|terca a domingo|segunda a sexta|todos os dias|cartazes raros)\b", t):
        return True
    # Fragmentos de data sem título de espetáculo (ex.: "4 de dezembro sexta feira 20h 5 de dezembro...")
    sem_datas = re.sub(
        r"\b(\d{1,2}\s*(de\s*)?(janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)|\d{1,2}h\d{0,2}|segunda|terca|quarta|quinta|sexta|sabado|domingo|feira)\b",
        " ", t
    )
    if len(re.findall(r"[a-z]{3,}", sem_datas)) < 1:
        return True
    return False


_TERMOS_COMERCIAIS_EVITAR = (
    "reveillon",
    "pre reveillon",
    "baile do",
    "pool party",
    "festa na piscina",
    "carnival edition",
    "open bar",
    "camarote",
    "sunset",
    "pagodjafa",
    "pagodjafas",
    "pagode",
    "sertanejo",
    "forrozinho",
    "funk",
    "balada",
    "we make better days",
    "quiosque",
    "quiosque forca",
)


def _eh_evento_comercial_evitar(titulo, desc="", local="", fonte=""):
    """Bloqueia festas comerciais genéricas, réveillons, camarotes e afins (sem acento/caixa)."""
    blob = norm_texto(f"{titulo} {desc} {local} {fonte}")
    if not blob:
        return False
    for termo in _TERMOS_COMERCIAIS_EVITAR:
        if re.search(r"\b" + re.escape(termo) + r"\b", blob):
            return True
    return False


def _evento_fora_do_rio(texto, fonte_nome=""):
    nt = norm_texto(texto)
    for cid in CIDADES_FORA_RJ:
        if cid in nt and "rio de janeiro" not in nt:
            return True
    # Se for busca da Caixa Cultural na Bilheteria Digital, exige menção a caixa cultural ou rio
    if "caixa cultural" in norm_texto(fonte_nome):
        if "caixa cultural" not in nt and "rio de janeiro" not in nt:
            return True
    return False


def _normalizar_espacos_camelcase(texto):
    """Insere espaço em junções CamelCase de HTML colado (ex.: 'CuradoriaClaudia' -> 'Curadoria Claudia'), preservando marcas curtas como 'ArtRio'."""
    if not texto:
        return ""
    return re.sub(r"([a-zà-öø-ÿ]{4,})([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{2,})", r"\1 \2", str(texto))


def _deduplicar_titulo_repetido(titulo):
    """Remove repetição literal de título/prefixo (ex.: 'ArtRio 17a. edição | ... ArtRio 17a. edição')."""
    t = re.sub(r"\s+", " ", str(titulo or "")).strip()
    m = re.match(r"^(.{6,}?)\s+(?:\1)$", t, flags=re.I)
    if m:
        return m.group(1).strip()
    m2 = re.match(r"^(.{8,45}?)\s+\1\b(.*)$", t, flags=re.I)
    if m2:
        return (m2.group(1) + m2.group(2)).strip()
    # Prefixo antes de '|' repetido no final da string
    if "|" in t:
        pref = t.split("|", 1)[0].strip()
        if len(pref) >= 8 and t.lower().endswith(pref.lower()) and len(t) > len(pref) + 5:
            t = t[:-len(pref)].rstrip(" |-–—").strip()
    return t


def _limpar_local_nome(local):
    s = re.sub(r"\s+", " ", str(local or "")).strip()
    s = re.sub(r"\s*\(pr[oó]ximo\s+m[eê]s\)\s*$", "", s, flags=re.I).strip()
    s = re.sub(r"\bRio de Janeiro\s*\.\s*RJ\b", "Rio de Janeiro", s, flags=re.I)
    return s


def _eh_noticia_clipping(link, texto=""):
    l = str(link or "").lower()
    if "/noticias/" not in l and "/noticia/" not in l:
        return False
    t = norm_texto(texto)
    return bool(
        re.search(r"\bpor\b.{0,80}@oglobo\.com\.br", str(texto or ""), flags=re.I)
        or "segundo caderno" in t
        or re.search(r"\bpor\b.{0,60}@[a-z0-9.-]+\.(com|br|org)", str(texto or ""), flags=re.I)
    )


def _limpar_texto_wp_rss(txt):
    t = str(txt or "")
    t = re.sub(r"\s*The post\b.*?appeared first on\b[^.]*\.?\s*", " ", t, flags=re.I | re.S)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _combinar_excerpt_content(excerpt_html, content_html):
    exc = _limpar_texto_wp_rss(BeautifulSoup(excerpt_html or "", "html.parser").get_text(" "))
    cnt = _limpar_texto_wp_rss(BeautifulSoup(content_html or "", "html.parser").get_text(" "))
    if cnt and exc:
        exc_base = re.sub(r"\s*(\[…\]|\[\.\.\.\]|…|\.\.\.)\s*$", "", exc).strip()
        if exc_base and norm_texto(cnt).startswith(norm_texto(exc_base)[:80]):
            return cnt
        if norm_texto(exc_base) and norm_texto(exc_base) in norm_texto(cnt):
            return cnt
        return f"{exc_base} {cnt}".strip()
    return cnt or exc


def _inferir_tipo_e_regiao_evento(titulo, desc, local, padrao, json_ld_type=""):
    blob = norm_texto(f"{titulo} {desc} {local}")
    tipo = padrao["tipo"]
    nome_f = norm_texto(padrao["nome"])
    eh_music_event = "musicevent" in str(json_ld_type or "").lower()
    if "songkick" in nome_f or eh_music_event:
        if any(w in blob for w in ("sinfon", "orquestra", "recital", "opera", "bale", "camara", "violino", "piano", "quebra nozes", "concerto")):
            tipo = "erudita"
        else:
            tipo = "musica"
    elif any(k in nome_f for k in ("sympla", "bilheteria", "sesc", "agenda cultural")):
        if any(w in blob for w in ("sinfon", "orquestra", "recital", "opera", "bale", "camara", "violino", "piano", "quebra nozes", "concerto")):
            tipo = "erudita"
        elif any(w in blob for w in ("livro", "literat", "lancamento de livro", "bienal do livro", "feira literaria", "autografos", "clube de leitura")):
            tipo = "livros"
        elif any(w in blob for w in ("exposicao", "museu", "galeria", "mostra de arte", "pintura", "escultura", "fotografia")):
            tipo = "artes"
        elif any(w in blob for w in ("teatro", "peca", "espetaculo", "musical", "dramaturgia", "danca")):
            tipo = "teatro"
        elif any(w in blob for w in ("cinema", "filme", "mostra de cinema", "cine", "sessao")):
            tipo = "cinema"
        elif any(w in blob for w in ("show", "banda", "rock", "jazz", "samba", "dj", "turne", "festival")):
            tipo = "musica"
    reg = norm_regiao(padrao["regiao"], padrao["bairro"], f"{local} {titulo} {desc}")
    return tipo, reg


_TERMOS_AVISO_EDITORIAL = (
    "encerrada",
    "inscricoes",
    "incricoes",
    "incricoes abertas",
    "envie o seu projeto",
    "envie seu projeto",
    "matricula",
    "processo seletivo",
    "fechada",
    "convocatoria",
    "resultado",
)


def _eh_aviso_editorial(texto):
    """Identifica avisos editoriais/administrativos que não são eventos culturais."""
    blob = norm_texto(texto)
    if not blob:
        return False
    return any(re.search(r"\b" + re.escape(t) + r"\b", blob) for t in _TERMOS_AVISO_EDITORIAL)


def _deve_rolar_proximo_ano(mes_evento, hoje_date=None):
    """Só permite rolar data sem ano para ano+1 quando estamos em nov/dez e o evento é em jan–mar."""
    ref = hoje_date or datetime.date.today()
    return ref.month in (11, 12) and mes_evento in (1, 2, 3)


def _parse_data_br_ou_extenso(raw_str, ano_padrao=None, permitir_bump=True, hoje_date=None):
    """Converte uma data BR (DD/MM[/YY|YYYY]), ISO (YYYY-MM-DD) ou por extenso em YYYY-MM-DD."""
    if not raw_str:
        return None
    ref_date = hoje_date or datetime.date.today()
    ano_ref = ano_padrao or ref_date.year
    s = raw_str.strip().lower()
    m_iso = re.match(r"^(20\d{2})-(\d{2})-(\d{2})$", s)
    if m_iso:
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            return None
    m_ext = re.match(
        r"^(\d{1,2})\s*(?:de\s+)?(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?(20\d{2}))?$",
        s,
    )
    if m_ext:
        d = int(m_ext.group(1))
        m = MESES_PT.get(norm_texto(m_ext.group(2)))
        ano = int(m_ext.group(3)) if m_ext.group(3) else ano_ref
        if m and 1 <= d <= 31:
            try:
                cand = datetime.date(ano, m, d)
                if permitir_bump and not m_ext.group(3) and _deve_rolar_proximo_ano(m, ref_date):
                    cand = datetime.date(ano + 1, m, d)
                return cand.isoformat()
            except ValueError:
                return None
    m_br = re.match(r"^(\d{1,2})/(\d{1,2})(?:/(20\d{2}|\d{2}))?$", s)
    if m_br:
        d, m, y = int(m_br.group(1)), int(m_br.group(2)), m_br.group(3)
        ano = int(y) if y and len(y) == 4 else (2000 + int(y) if y else ano_ref)
        if 1 <= m <= 12 and 1 <= d <= 31:
            try:
                cand = datetime.date(ano, m, d)
                if permitir_bump and not y and _deve_rolar_proximo_ano(m, ref_date):
                    cand = datetime.date(ano + 1, m, d)
                return cand.isoformat()
            except ValueError:
                return None
    return None


def _extrair_intervalo_datas_texto(texto, hoje_iso=None, permitir_bump=True):
    """Extrai intervalo (inicio, fim, hora) de texto livre: 'DD/MM[/YY] a DD/MM[/YY]', 'de 22 a 25 de setembro', 'Até DD/MM[/YY]' ou data simples."""
    if not texto:
        return None, None, None
    hoje = hoje_iso or datetime.date.today().isoformat()
    hoje_date = datetime.date.fromisoformat(hoje[:10])
    dt_ini = None
    dt_fim = None

    # Intervalo DD/MM[/YY|YYYY] a DD/MM[/YY|YYYY]
    m_rng_br = re.search(
        r"\b(\d{1,2}/\d{1,2}(?:/(?:20\d{2}|\d{2}))?)\s*(?:a|at[eé]|[–—-])\s*(\d{1,2}/\d{1,2}(?:/(?:20\d{2}|\d{2}))?)\b",
        texto,
        flags=re.I,
    )
    if m_rng_br:
        d1 = _parse_data_br_ou_extenso(m_rng_br.group(1), ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
        d2 = _parse_data_br_ou_extenso(m_rng_br.group(2), ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
        if d1 and d2:
            if d2 < d1 and not re.search(r"/(?:20\d{2}|\d{2})$", m_rng_br.group(2)):
                dt1_obj = datetime.date.fromisoformat(d1)
                dt2_obj = datetime.date.fromisoformat(d2)
                if dt1_obj.month >= 10 and dt2_obj.month <= 3:
                    try:
                        d2 = datetime.date(dt2_obj.year + 1, dt2_obj.month, dt2_obj.day).isoformat()
                    except ValueError:
                        pass
            dt_ini, dt_fim = d1, d2

    # Intervalo mesmo mês: "de 22 a 25 de setembro [de 2027]" ou "8 a 12 de setembro [de 2027]"
    if not dt_ini:
        m_rng_mes = re.search(
            r"\b(?:de\s+)?(\d{1,2})\s*(?:a|at[eé]|[–—-])\s*(\d{1,2})\s*(?:de\s+)?(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?(20\d{2}))?\b",
            texto,
            flags=re.I,
        )
        if m_rng_mes:
            d1_s = f"{m_rng_mes.group(1)} de {m_rng_mes.group(3)}" + (f" de {m_rng_mes.group(4)}" if m_rng_mes.group(4) else "")
            d2_s = f"{m_rng_mes.group(2)} de {m_rng_mes.group(3)}" + (f" de {m_rng_mes.group(4)}" if m_rng_mes.group(4) else "")
            d1 = _parse_data_br_ou_extenso(d1_s, ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
            d2 = _parse_data_br_ou_extenso(d2_s, ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
            if d1 and d2:
                dt_ini, dt_fim = d1, d2

    # Intervalo por extenso: "10 de dezembro a 25 de janeiro de 2027"
    if not dt_ini:
        m_rng_ext = re.search(
            r"\b(\d{1,2}\s*(?:de\s+)?(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?20\d{2})?)\s*(?:a|at[eé]|[–—-])\s*(\d{1,2}\s*(?:de\s+)?(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?20\d{2})?)\b",
            texto,
            flags=re.I,
        )
        if m_rng_ext:
            d1 = _parse_data_br_ou_extenso(m_rng_ext.group(1), ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
            d2 = _parse_data_br_ou_extenso(m_rng_ext.group(2), ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
            if d1 and d2:
                if d2 < d1 and not re.search(r"20\d{2}$", m_rng_ext.group(2)):
                    dt1_obj = datetime.date.fromisoformat(d1)
                    dt2_obj = datetime.date.fromisoformat(d2)
                    if dt1_obj.month >= 10 and dt2_obj.month <= 3:
                        try:
                            d2 = datetime.date(dt2_obj.year + 1, dt2_obj.month, dt2_obj.day).isoformat()
                        except ValueError:
                            pass
                dt_ini, dt_fim = d1, d2

    # "Até DD/MM[/YY|YYYY]" ou "Até DD de mês"
    if not dt_ini:
        m_ate = re.search(
            r"\bat[eé]\s+(?:o\s+dia\s+)?(\d{1,2}/\d{1,2}(?:/(?:20\d{2}|\d{2}))?|\d{1,2}\s*(?:de\s+)?(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?20\d{2})?)\b",
            texto,
            flags=re.I,
        )
        if m_ate:
            d_ate = _parse_data_br_ou_extenso(m_ate.group(1), ano_padrao=hoje_date.year, permitir_bump=permitir_bump, hoje_date=hoje_date)
            if d_ate:
                dt_ini = hoje
                dt_fim = d_ate

    dt_simples, hora = _extrair_datas_horas_texto(texto, hoje_iso=hoje, permitir_bump=permitir_bump)
    if not dt_ini:
        dt_ini = dt_simples
        dt_fim = dt_simples
    return dt_ini, dt_fim, hora


def _extrair_datas_horas_texto(texto, hoje_iso=None, permitir_bump=True):
    """Extrai data ISO (YYYY-MM-DD) e hora ('20h', '19h30') de texto livre, incluindo meses em português."""
    if not texto:
        return None, None
    ref_date = datetime.date.fromisoformat(hoje_iso[:10]) if hoje_iso else datetime.date.today()
    dt_iso = None
    m_iso = re.search(r"(20\d{2}-\d{2}-\d{2})", texto)
    if m_iso:
        dt_iso = m_iso.group(1)
    else:
        m_ext = re.search(
            r"\b(\d{1,2})\s*(?:de\s+)?(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)(?:\s*(?:de\s+)?(20\d{2}))?\b",
            texto.lower(),
        )
        if m_ext:
            d = int(m_ext.group(1))
            m_str = norm_texto(m_ext.group(2))
            m = MESES_PT.get(m_str)
            ano = int(m_ext.group(3)) if m_ext.group(3) else ref_date.year
            if m and 1 <= d <= 31:
                try:
                    cand = datetime.date(ano, m, d)
                    if permitir_bump and not m_ext.group(3) and _deve_rolar_proximo_ano(m, ref_date):
                        cand = datetime.date(ano + 1, m, d)
                    dt_iso = cand.isoformat()
                except ValueError:
                    dt_iso = None
        if not dt_iso:
            m_br = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}|\d{2}))?\b", texto)
            if m_br:
                d, m, y = int(m_br.group(1)), int(m_br.group(2)), m_br.group(3)
                ano = int(y) if y and len(y) == 4 else (2000 + int(y) if y else ref_date.year)
                if 1 <= m <= 12 and 1 <= d <= 31:
                    try:
                        cand = datetime.date(ano, m, d)
                        if permitir_bump and not y and _deve_rolar_proximo_ano(m, ref_date):
                            cand = datetime.date(ano + 1, m, d)
                        dt_iso = cand.isoformat()
                    except ValueError:
                        dt_iso = None
    hora = None
    # Evita capturar dia do mês após "18H 15 de Maio"
    m_h = re.search(r"\b([01]?\d|2[0-3])\s*h(?:([0-5]\d)(?!\s*de\b))?\b|\b([01]?\d|2[0-3]):([0-5]\d)\b", texto.lower())
    if m_h:
        hh = int(m_h.group(1) if m_h.group(1) is not None else m_h.group(3))
        mm = m_h.group(2) if m_h.group(1) is not None else m_h.group(4)
        if 0 <= hh <= 23:
            hora = f"{hh}h{mm}" if (mm and mm != "00") else f"{hh}h"
    return dt_iso, hora


def _extrair_json_ld_eventos(soup, base_url, padrao):
    out = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        objs = data if isinstance(data, list) else (data.get("@graph", [data]) if isinstance(data, dict) else [])
        for obj in objs:
            if not isinstance(obj, dict):
                continue
            t_type = str(obj.get("@type", ""))
            if "Event" not in t_type:
                continue
            titulo = _deduplicar_titulo_repetido(
                _normalizar_espacos_camelcase(re.sub(r"\s+", " ", str(obj.get("name") or "")).strip())
            )
            if len(titulo) < 4:
                continue
            st = str(obj.get("startDate") or "")
            en = str(obj.get("endDate") or "")
            dt_ini = st[:10] if re.match(r"20\d{2}-\d{2}-\d{2}", st) else None
            dt_fim = en[:10] if re.match(r"20\d{2}-\d{2}-\d{2}", en) else dt_ini
            hora = None
            m_hr = re.search(r"T(\d{2}):(\d{2})", st)
            if m_hr:
                hora = f"{int(m_hr.group(1))}h{m_hr.group(2) if m_hr.group(2) != '00' else ''}"
            ate = None
            m_ate = re.search(r"T(\d{2}):(\d{2})", en)
            if m_ate:
                ate = f"{int(m_ate.group(1))}h{m_ate.group(2) if m_ate.group(2) != '00' else ''}"
            loc = obj.get("location")
            local_nome = padrao["nome"]
            if isinstance(loc, dict) and loc.get("name"):
                local_nome = str(loc.get("name")).strip()
            local_nome = _limpar_local_nome(local_nome)
            link = obj.get("url") or base_url
            if link.startswith("/"):
                u = urllib.parse.urlparse(base_url)
                link = f"{u.scheme}://{u.netloc}{link}"
            desc = _normalizar_espacos_camelcase(re.sub(r"\s+", " ", str(obj.get("description") or "")).strip())
            desc = re.sub(r"\bRio de Janeiro\s*\.\s*RJ\b", "Rio de Janeiro", desc, flags=re.I)
            if (
                _titulo_eh_lixo(titulo, link)
                or _eh_aviso_editorial(titulo)
                or _eh_noticia_clipping(link, f"{titulo} {desc}")
                or _evento_fora_do_rio(f"{titulo} {desc} {local_nome}", padrao["nome"])
                or _eh_evento_comercial_evitar(titulo, desc, local_nome, padrao["nome"])
            ):
                continue
            tipo_inf, reg_inf = _inferir_tipo_e_regiao_evento(titulo, desc, local_nome, padrao, json_ld_type=t_type)
            out.append({
                "titulo": titulo[:120],
                "inicio": dt_ini,
                "fim": dt_fim,
                "hora": hora,
                "ate": ate,
                "local": local_nome,
                "bairro": padrao["bairro"],
                "regiao": reg_inf,
                "tipo": tipo_inf,
                "link": link,
                "sobre": desc[:320] or f"Programação em {local_nome} ({padrao['bairro']}).",
                "origem_data": padrao["origem_data"],
                "leitura_indireta": padrao.get("leitura_indireta", False),
            })
    return out


def _limpar_boilerplate_ccbb(texto):
    s = _html_lib.unescape(str(texto or ""))
    s = re.sub(
        r"(?:Ingressos\s*)?(?:[L?]|1[02468])?\s*Classifica[cç][aã]o\s+(?:Livre|1[02468]\s*anos?|Verificar(?:\s+Programa[cç][aã]o)?|\?)\s*(?:Programa[cç][aã]o)?",
        " ",
        s,
        flags=re.I,
    )
    s = re.sub(r"\bComprar\s+ingressos?\b", " ", s, flags=re.I)
    s = re.sub(r"\bIngressos\s+(?:esgotados|dispon[ií]veis|gratuitos?)\b", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" -–—|·:")
    return s


def _parse_data_abbr_pt_en(dd_str, mes_str, ref_date=None):
    ref = ref_date or datetime.date.today()
    m = MESES_PT_EN_ABBR.get(norm_texto(mes_str)[:3])
    if not m:
        return None
    d = int(dd_str)
    if not (1 <= d <= 31):
        return None
    ano = ref.year
    if ref.month >= 11 and m <= 3:
        ano += 1
    try:
        return datetime.date(ano, m, d).isoformat()
    except ValueError:
        return None


def _extrair_artrio_agenda(html, base_url, padrao, hoje_iso=None):
    """Extrai exposições do Rio de https://artrio.com/agenda-cultural/."""
    hoje = hoje_iso or datetime.date.today().isoformat()
    ref_date = datetime.date.fromisoformat(hoje[:10])
    soup = BeautifulSoup(html, "html.parser")
    u = urllib.parse.urlparse(base_url)
    evs = []
    vistas = set()

    for h2 in soup.find_all("h2"):
        h2_txt = re.sub(r"\s+", " ", h2.get_text(" ", strip=True)).strip()
        if not h2_txt or norm_texto(h2_txt) in ("agenda cultural", "gostou") or "|" not in h2_txt:
            continue
        if "artrio 17a" in norm_texto(h2_txt):
            continue

        partes = [p.strip() for p in h2_txt.split("|", 1)]
        local_card = _limpar_local_nome(partes[0])
        titulo_card = _deduplicar_titulo_repetido(_normalizar_espacos_camelcase(partes[1]))
        if not titulo_card or _titulo_eh_lixo(titulo_card):
            continue

        card_a = h2.find_parent("a", href=True)
        card = card_a or h2.find_parent(["article", "li", "div"])
        if not card:
            continue

        href = ""
        if card_a and card_a.get("href"):
            href = card_a["href"].strip()
        else:
            a_el = card.find("a", href=True)
            if a_el:
                href = a_el["href"].strip()
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        if not href:
            href = base_url

        # Extrair datas como "15.DEC - 21.FEB", "12.DEC - 10.MAR", "07.NOV - 01.FEB" (PT ou EN)
        card_txt = re.sub(r"\s+", " ", card.get_text(" ", strip=True))
        dt_ini, dt_fim = None, None
        m_rng = re.search(
            r"\b(\d{1,2})[./\s]+([A-Za-zÀ-ÿ]{3})\.?\s*[–—-]\s*(\d{1,2})[./\s]+([A-Za-zÀ-ÿ]{3})\.?\b",
            card_txt,
        )
        if m_rng:
            d1_m = MESES_PT_EN_ABBR.get(norm_texto(m_rng.group(2))[:3])
            d2_m = MESES_PT_EN_ABBR.get(norm_texto(m_rng.group(4))[:3])
            if d1_m and d2_m:
                d1_ano = ref_date.year
                if ref_date.month <= 2 and d1_m >= 10:
                    d1_ano -= 1
                d2_ano = d1_ano + 1 if d2_m < d1_m else d1_ano
                try:
                    dt_ini = datetime.date(d1_ano, d1_m, int(m_rng.group(1))).isoformat()
                    dt_fim = datetime.date(d2_ano, d2_m, int(m_rng.group(3))).isoformat()
                except ValueError:
                    dt_ini, dt_fim = None, None
        if not dt_ini:
            dt_ini, dt_fim, _ = _extrair_intervalo_datas_texto(card_txt, hoje_iso=hoje)
        if not dt_ini:
            continue
        if dt_fim and dt_fim < hoje:
            continue

        # Sinopse e endereço (nos <small> ou <p> do card)
        smalls = card.find_all("small")
        sinopse = ""
        endereco_txt = ""
        for sm in smalls:
            sm_txt = re.sub(r"\s+", " ", sm.get_text(" ", strip=True)).strip()
            if sm.find("i"):
                endereco_txt = sm_txt
            elif not sinopse and len(sm_txt) > 20:
                sinopse = sm_txt.lstrip(". ").strip()
        if not sinopse:
            p_el = card.find("p")
            if p_el:
                sinopse = re.sub(r"\s+", " ", p_el.get_text(" ", strip=True)).strip()

        # Filtrar locais fora do Rio
        blob_loc = norm_texto(f"{local_card} {endereco_txt}")
        if any(tok in blob_loc for tok in _ARTRIO_NAO_RIO_TOKENS):
            continue
        # Checar sigla "SP" isolada no endereço/local
        if re.search(r"\bsp\b", blob_loc) and "rio de janeiro" not in blob_loc and "rj" not in blob_loc.split():
            continue
        if _evento_fora_do_rio(f"{local_card} {endereco_txt}", padrao.get("nome", "")):
            continue

        chave = (norm_texto(titulo_card), norm_texto(local_card))
        if chave in vistas:
            continue
        vistas.add(chave)

        reg_inf = norm_regiao("", "", f"{local_card} {endereco_txt}")
        bairro_inf = padrao.get("bairro", "Rio de Janeiro")
        for b_cand in ("Ipanema", "Leblon", "Botafogo", "Flamengo", "Gávea", "Copacabana", "Jardim Botânico", "Tijuca", "Centro", "Lapa", "Praça Mauá", "Glória", "Catete", "Santa Teresa", "Urca"):
            if norm_texto(b_cand) in norm_texto(f"{local_card} {endereco_txt}"):
                bairro_inf = b_cand
                break

        evs.append({
            "titulo": titulo_card[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": None,
            "ate": None,
            "local": local_card,
            "bairro": bairro_inf,
            "regiao": reg_inf,
            "tipo": "artes",
            "link": href,
            "sobre": (sinopse or f"Exposição em cartaz em {local_card}.")[:320],
            "origem_data": padrao.get("origem_data", "oficial"),
            "leitura_indireta": False,
        })
    return evs


def _extrair_fgv_arte(html, base_url, padrao, hoje_iso=None):
    """Extrai exposições ativas de https://arte.fgv.br/agenda/exposicoes."""
    hoje = hoje_iso or datetime.date.today().isoformat()
    soup = BeautifulSoup(html, "html.parser")
    u = urllib.parse.urlparse(base_url)
    links = []
    vistas = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if "/exposicao/" not in href:
            continue
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        href = href.split("#")[0].rstrip("/")
        if href in vistas:
            continue
        vistas.add(href)
        links.append(href)
        if len(links) >= 10:
            break

    evs = []
    for sub_url in links:
        st, sub_html = http_get_status(sub_url, timeout=10)
        if st != 200:
            continue
        sub_soup = _limpar_soup_navegacao(BeautifulSoup(sub_html, "html.parser"))
        h1 = sub_soup.find("h1")
        if not h1:
            continue
        tit = _deduplicar_titulo_repetido(re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip())
        if not tit or _titulo_eh_lixo(tit, sub_url):
            continue

        main_el = sub_soup.find("main") or sub_soup.find("article") or sub_soup
        corpo = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True)).strip()
        # Extrair intervalo de datas ("16 Novembro 2026 - 21 Fevereiro 2027" etc.)
        dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(corpo[:1500], hoje_iso=hoje, permitir_bump=False)
        if not dt_ini:
            continue
        if dt_fim and dt_fim < hoje:
            continue

        # Sinopse: primeiro <p> substancial da página de detalhes
        sinopse = ""
        for p_el in main_el.find_all("p"):
            pt = re.sub(r"\s+", " ", p_el.get_text(" ", strip=True)).strip()
            if len(pt) >= 60 and not re.search(r"enable javascript|cookie|praia de botafogo, 190|entrada livre", pt, flags=re.I):
                sinopse = pt
                break
        if not sinopse:
            og_desc = sub_soup.find("meta", property="og:description")
            if og_desc and og_desc.get("content"):
                sinopse = re.sub(r"\s+", " ", og_desc["content"]).strip()

        evs.append({
            "titulo": tit[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": hora or "10h",
            "ate": "20h",
            "local": "Centro Cultural FGV Arte",
            "bairro": "Botafogo",
            "regiao": "zona-sul",
            "tipo": "artes",
            "link": sub_url,
            "sobre": (sinopse or f"Exposição em cartaz no Centro Cultural FGV Arte (Botafogo).")[:320],
            "origem_data": "oficial",
            "leitura_indireta": False,
        })
    return evs


def _extrair_ccbb_detalhes(html, base_url, padrao):
    """No CCBB Rio, segue os links individuais de cada evento onde estão horários e datas."""
    soup = _limpar_soup_navegacao(BeautifulSoup(html, "html.parser"))
    evs = _extrair_json_ld_eventos(soup, base_url, padrao)
    links_eventos = []
    vistas = set()
    u = urllib.parse.urlparse(base_url)
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        if "/rio-de-janeiro/programacao/" in href and href.rstrip("/") != base_url.rstrip("/"):
            if any(q in href.lower() for q in ("?cartaz=", "?filtro=", "?filter=", "#", "javascript:")):
                continue
            if href in vistas:
                continue
            txt = re.sub(r"\s+", " ", a.get_text()).strip()
            eh_saiba_mais = norm_texto(txt) in ("saiba mais", "leia mais", "ver mais", "mais detalhes", "")
            fallback_tit = "" if eh_saiba_mais else txt
            if not fallback_tit:
                card = a.find_parent(["article", "li", "div"])
                if card:
                    h_card = card.find(["h1", "h2", "h3", "h4", "strong"])
                    if h_card:
                        fallback_tit = re.sub(r"\s+", " ", h_card.get_text()).strip()
                    else:
                        img_card = card.find("img", alt=True)
                        if img_card and img_card.get("alt"):
                            fallback_tit = str(img_card["alt"]).strip()
            if not eh_saiba_mais and _titulo_eh_lixo(txt, href):
                continue
            vistas.add(href)
            links_eventos.append((href, fallback_tit))
        if len(links_eventos) >= 15:
            break

    hoje_iso = datetime.date.today().isoformat()
    for sub_url, fallback_tit in links_eventos:
        st, sub_html = http_get_status(sub_url, timeout=9)
        if st != 200:
            continue
        raw_soup = BeautifulSoup(sub_html, "html.parser")
        og_desc_el = raw_soup.find("meta", property="og:description")
        og_desc = _html_lib.unescape(str(og_desc_el.get("content") or "")).strip() if og_desc_el else ""
        og_tit_el = raw_soup.find("meta", property="og:title")
        og_tit = _html_lib.unescape(str(og_tit_el.get("content") or "")).strip() if og_tit_el else ""
        og_tit = re.sub(r"\s*[-|–—]\s*CCBB.*$", "", og_tit, flags=re.I).strip()

        sub_soup = _limpar_soup_navegacao(BeautifulSoup(sub_html, "html.parser"))
        sub_json = _extrair_json_ld_eventos(raw_soup, sub_url, padrao)
        if sub_json:
            for item in sub_json:
                item["sobre"] = _limpar_boilerplate_ccbb(item.get("sobre") or "")[:280]
                if "exposi" in norm_texto(item.get("titulo", "") + " " + item.get("sobre", "")[:200]):
                    item["tipo"] = "artes"
                if not item.get("fim") or str(item["fim"])[:10] >= hoje_iso:
                    evs.append(item)
            continue

        h1 = sub_soup.find("h1") or sub_soup.find("h2")
        tit = re.sub(r"\s+", " ", h1.get_text()).strip() if h1 else ""
        if not tit or norm_texto(tit) in ("programacao", "ccbb", "rio de janeiro", "menu"):
            tit = og_tit or fallback_tit
        if not tit or _titulo_eh_lixo(tit, sub_url) or _eh_aviso_editorial(tit):
            continue

        main_el = sub_soup.find("article") or sub_soup.find("main") or sub_soup
        # Remove cards relacionados/sidebars/carrosséis dentro do container para não herdar datas de outros eventos
        for rel in main_el.find_all(["aside", "section", "div", "ul"]):
            if not getattr(rel, "attrs", None):
                continue
            ident = " ".join(
                [str(rel.get("id") or "")]
                + ([str(c) for c in (rel.get("class") or [])])
            ).lower()
            if re.search(r"(relacionad|related|sidebar|outras|tambem|veja-mais|carrossel|carousel|slider|swiper|other-events|mais-eventos|proximos|newsletter|cookie)", ident):
                rel.decompose()
        corpo_txt = re.sub(r"\s+", " ", main_el.get_text(" ")).strip()
        corpo_txt = re.split(
            r"\b(?:veja\s+tamb[eé]m|outras\s+atra[cç][oõ]es|voc[eê]\s+tamb[eé]m\s+pode\s+gostar|programa[cç][aã]o\s+relacionada|outros\s+eventos)\b",
            corpo_txt,
            maxsplit=1,
            flags=re.I,
        )[0].strip()

        # Coletar também texto da faixa de cabeçalho próxima ao h1/h2
        topo_strip = ""
        if h1 and h1.parent:
            topo_strip = re.sub(r"\s+", " ", h1.parent.get_text(" ")).strip()
            if h1.parent.parent:
                topo_strip += " " + re.sub(r"\s+", " ", h1.parent.parent.get_text(" ")).strip()[:600]
        corpo_txt_full = re.sub(r"\s+", " ", (sub_soup.find("body") or sub_soup).get_text(" ")).strip()

        # Ordem de busca de datas: og:description -> faixa do topo -> corpo principal -> fallback no body
        dt_ini, dt_fim, hora = (None, None, None)
        for fonte_dt in (og_desc, topo_strip, corpo_txt[:1800], corpo_txt_full[:2400]):
            if not fonte_dt:
                continue
            dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(fonte_dt, hoje_iso=hoje_iso)
            if dt_ini:
                break
        if not dt_ini:
            m_ate = re.search(r"\b(?:at[eé]|in[ií]cio)\s*[:\-]?\s*(\d{1,2}/\d{1,2}(?:/\d{2,4})?)", (og_desc + " " + corpo_txt_full[:2000]), flags=re.I)
            if m_ate:
                dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(m_ate.group(0), hoje_iso=hoje_iso)

        eh_permanente = bool(re.search(r"\bpermanente\b", (og_desc + " " + corpo_txt[:500] + " " + corpo_txt_full[:1200]), flags=re.I))
        if eh_permanente and not dt_ini:
            dt_ini = hoje_iso
            dt_fim = hoje_iso
        if not dt_ini:
            continue
        if dt_fim and dt_fim < hoje_iso:
            continue

        sobre_base = og_desc if len(og_desc) >= 40 else corpo_txt
        sobre_limpo = _limpar_boilerplate_ccbb(sobre_base)
        # Se ainda começar com o título literal, preserva conteúdo útil
        sobre_limpo = _normalizar_espacos_camelcase(sobre_limpo).strip()
        if not sobre_limpo:
            sobre_limpo = _limpar_boilerplate_ccbb(corpo_txt) or f"Programação em cartaz no CCBB Rio."

        ctx_class = norm_texto(tit + " " + sobre_limpo[:400])
        if any(w in norm_texto(tit) for w in ("exposicao", "exposi", "mostra de arte")) or re.search(r"\bexposi[cç][aã]o\b", (og_desc + " " + sobre_limpo[:260]), flags=re.I):
            tipo_ev = "artes"
        elif any(w in ctx_class for w in ("orquestra", "recital", "camara", "sinfon", "pian", "violino", "concert")):
            tipo_ev = "erudita"
        elif "cinema" in ctx_class or "mostra" in norm_texto(tit):
            tipo_ev = "cinema"
        else:
            tipo_ev = "artes"

        evs.append({
            "titulo": _deduplicar_titulo_repetido(_normalizar_espacos_camelcase(tit))[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": hora,
            "ate": None,
            "local": "CCBB Rio",
            "bairro": "Centro",
            "regiao": "centro",
            "tipo": tipo_ev,
            "link": sub_url,
            "sobre": sobre_limpo[:280],
            "origem_data": "oficial",
            "leitura_indireta": False,
        })
    return evs


def _extrair_artequeacontece_wp(payload, base_url, padrao, hoje_iso=None):
    """Extrai eventos do endpoint WP REST API (tribe_events) do ArteQueAcontece com JSON-LD das páginas individuais."""
    hoje = hoje_iso or datetime.date.today().isoformat()
    try:
        items = json.loads(payload)
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    evs = []
    detalhes_buscados = 0
    for item in items[:20]:
        if not isinstance(item, dict):
            continue
        tit_raw = _html_lib.unescape(str((item.get("title") or {}).get("rendered") or ""))
        tit = re.sub(r"<[^>]+>", "", tit_raw).strip()
        tit = _html_lib.unescape(tit)
        if not tit or _titulo_eh_lixo(tit, item.get("link", "")) or _eh_aviso_editorial(tit):
            continue
        link = str(item.get("link") or base_url).strip()
        excerpt_html = str((item.get("excerpt") or {}).get("rendered") or "")
        content_html = str((item.get("content") or {}).get("rendered") or "")
        texto_limpo = _html_lib.unescape(_combinar_excerpt_content(excerpt_html, content_html))

        dt_ini, dt_fim, hora = None, None, None
        local = ""
        desc_ld = ""

        # Buscar schema.org/Event JSON-LD na página do evento (até 15)
        if detalhes_buscados < 15 and link.startswith("http"):
            detalhes_buscados += 1
            st_d, html_d = http_get_status(link, timeout=8)
            if st_d == 200:
                soup_d = BeautifulSoup(html_d, "html.parser")
                ld_evs = _extrair_json_ld_eventos(soup_d, link, padrao)
                if ld_evs:
                    ld0 = ld_evs[0]
                    dt_ini = ld0.get("inicio")
                    dt_fim = ld0.get("fim") or dt_ini
                    hora = ld0.get("hora")
                    if ld0.get("local") and norm_texto(ld0["local"]) != norm_texto(padrao["nome"]):
                        local = ld0["local"]
                    desc_ld = _html_lib.unescape(BeautifulSoup(ld0.get("sobre") or "", "html.parser").get_text(" ")).strip()

        if not dt_ini:
            dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(texto_limpo, hoje_iso=hoje)
        if not dt_ini:
            continue
        if dt_fim and dt_fim < hoje:
            continue

        sobre_final = desc_ld if len(desc_ld) >= 40 else texto_limpo
        if _evento_fora_do_rio(f"{tit} {local} {sobre_final[:400]}", padrao["nome"]):
            continue
        if not local:
            m_loc = re.search(r",\s*n[oa]\s+([^,.|–—-]{4,50})$", tit, flags=re.I)
            local = m_loc.group(1).strip() if m_loc else padrao["nome"]

        tipo_inf, reg_inf = _inferir_tipo_e_regiao_evento(tit, sobre_final[:300], local, padrao)
        evs.append({
            "titulo": tit[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": hora,
            "ate": None,
            "local": local,
            "bairro": padrao["bairro"],
            "regiao": reg_inf,
            "tipo": tipo_inf,
            "link": link,
            "sobre": sobre_final[:320] or f"Programação em {local}.",
            "origem_data": padrao["origem_data"],
            "leitura_indireta": False,
        })
    return evs


def _extrair_rss_eventos(xml_text, base_url, padrao, hoje_iso=None):
    """Extrai eventos de feeds RSS 2.0 abertos (ex.: Sesc RJ música, artes visuais e literatura)."""
    hoje = hoje_iso or datetime.date.today().isoformat()
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []
    evs = []
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}
    for it in root.findall(".//item"):
        tit = _html_lib.unescape(str(it.findtext("title") or "")).strip()
        link = str(it.findtext("link") or base_url).strip()
        if not tit or _titulo_eh_lixo(tit, link) or _eh_aviso_editorial(tit):
            continue
        desc_html = str(it.findtext("description") or "")
        enc_html = str(it.findtext("content:encoded", namespaces=ns) or "")
        texto = _combinar_excerpt_content(desc_html, enc_html)
        dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(texto, hoje_iso=hoje)
        if not dt_ini:
            continue
        if dt_fim and dt_fim < hoje:
            continue
        if _evento_fora_do_rio(f"{tit} {texto[:400]}", padrao["nome"]):
            continue
        if _eh_evento_comercial_evitar(tit, texto[:300], padrao["nome"], padrao["nome"]):
            continue
        tipo_inf, reg_inf = _inferir_tipo_e_regiao_evento(tit, texto[:300], padrao["nome"], padrao)
        evs.append({
            "titulo": tit[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": hora,
            "ate": None,
            "local": padrao["nome"],
            "bairro": padrao["bairro"],
            "regiao": reg_inf,
            "tipo": tipo_inf,
            "link": link,
            "sobre": texto[:320] or f"Programação em {padrao['nome']}.",
            "origem_data": padrao["origem_data"],
            "leitura_indireta": False,
        })
    return evs


def _extrair_estacao_detalhes(html, base_url, padrao, hoje_iso=None):
    """Adapter leve para Estação Net Cinema (grupoestacao.com.br): segue até 8 links /filme/<slug>/."""
    soup = BeautifulSoup(html, "html.parser")
    u = urllib.parse.urlparse(base_url)
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        if "/filme/" not in href.lower():
            continue
        if href not in links:
            links.append(href)
        if len(links) >= 8:
            break

    hoje = hoje_iso or datetime.date.today().isoformat()
    evs = []
    for sub_url in links:
        st, sub_html = http_get_status(sub_url, timeout=8)
        if st != 200:
            continue
        sub_soup = _limpar_soup_navegacao(BeautifulSoup(sub_html, "html.parser"))
        h_tit = None
        for h in sub_soup.find_all(["h1", "h2", "h3"]):
            ht = re.sub(r"\s+", " ", h.get_text()).strip()
            if ht and norm_texto(ht) not in ("sinopse", "menu", "buscar", "compartilhar", "programacao"):
                h_tit = ht
                break
        if not h_tit or _titulo_eh_lixo(h_tit, sub_url):
            continue
        corpo = re.sub(r"\s+", " ", sub_soup.get_text(" ")).strip()
        # Limpa cabeçalho/menu e texto promocional do Grupo Estação
        corpo = re.sub(r"Grupo\s+Esta[cç][aã]o\s*[-–—]\s*Os\s+filmes\s+da\s+sua\s+vida\s*(?:Menu\b)?", " ", corpo, flags=re.I)
        corpo = re.sub(r"\bLeia\s+a\s+Cr[ií]tica\s+do\s+Filme\b", " ", corpo, flags=re.I)
        corpo = re.sub(r"\s+", " ", corpo).strip()

        sinopse = ""
        m_sin = re.search(
            r"SINOPSE\s+(.{15,600}?)(?:\s+(?:Dire[cç][aã]o|Elenco|Dura[cç][aã]o)\s*:|\s+Estreia\b|\s+(?:SEGUNDA|TER[CÇ]A|QUARTA|QUINTA|SEXTA|S[AÁ]BADO|DOMINGO)\s+\d{1,2}/\d{1,2}|\s+Esta[cç][aã]o\s+(?:Claro|NET)\b|\s+N[aã]o\s+h[aá]\s+sess[oõ]es|\s+COMPARTILHAR|\s+Buscar:|\s+Copyright|\s+FICHA\s+T[EÉ]CNICA|$)",
            corpo,
            flags=re.I,
        )
        if m_sin:
            sinopse = m_sin.group(1).strip()
        elif corpo:
            # Remove prefixo repetido do título caso não haja marcador SINOPSE
            tmp = re.sub(r"^" + re.escape(h_tit) + r"\s*", "", corpo, flags=re.I).strip()
            tmp = re.split(
                r"\b(?:(?:SEGUNDA|TER[CÇ]A|QUARTA|QUINTA|SEXTA|S[AÁ]BADO|DOMINGO)\s+\d{1,2}/\d{1,2}|Esta[cç][aã]o\s+(?:Claro|NET)\b|N[aã]o\s+h[aá]\s+sess[oõ]es|COMPARTILHAR|Buscar:|Copyright)\b",
                tmp,
                maxsplit=1,
                flags=re.I,
            )[0].strip()
            sinopse = tmp[:280]
        # Strip trailing schedule junk if any slipped in
        sinopse = re.split(
            r"\b(?:(?:SEGUNDA|TER[CÇ]A|QUARTA|QUINTA|SEXTA|S[AÁ]BADO|DOMINGO)\s+\d{1,2}/\d{1,2}|Esta[cç][aã]o\s+(?:Claro|NET)\b|N[aã]o\s+h[aá]\s+sess[oõ]es)\b",
            sinopse,
            maxsplit=1,
            flags=re.I,
        )[0].strip()
        sinopse = re.sub(r"\bLeia\s+a\s+Cr[ií]tica\s+do\s+Filme\b", " ", sinopse, flags=re.I)
        sinopse = re.sub(r"\s+", " ", sinopse).strip()

        # Extrair ficha compacta (Direção / Elenco / Duração) quando disponível
        ficha_parts = []
        for rotulo in ("Dire[cç][aã]o", "Elenco", "Dura[cç][aã]o"):
            m_f = re.search(rf"\b({rotulo})\s*:?\s*([^|•\n]{{3,80}}?)(?=\s+(?:Dire[cç][aã]o|Elenco|Dura[cç][aã]o|G[eê]nero|Pa[ií]s|Estreia|SINOPSE|COMPARTILHAR|Esta[cç][aã]o|N[aã]o h[aá]|S[AÁ]BADO|DOMINGO|SEGUNDA|TER[CÇ]A|QUARTA|QUINTA|SEXTA)\b|$)", corpo, flags=re.I)
            if m_f:
                val = re.sub(r"\s+", " ", m_f.group(2)).strip(" .,-:")
                if val and norm_texto(val) not in norm_texto(sinopse):
                    ficha_parts.append(f"{m_f.group(1)}: {val}")
        sobre_final = sinopse
        if ficha_parts and len(sobre_final) < 260:
            ficha_txt = " · ".join(ficha_parts)
            sobre_final = f"{sobre_final} ({ficha_txt})" if sobre_final else ficha_txt

        # Não rolar datas passadas de estreia (ex: 17/09) para 2027-09-17; filmes em cartaz ficam em hoje
        dt_iso, hora = _extrair_datas_horas_texto(corpo, hoje_iso=hoje, permitir_bump=False)
        data_inicio = hoje if (not dt_iso or dt_iso < hoje) else dt_iso
        evs.append({
            "titulo": h_tit[:120],
            "inicio": data_inicio,
            "fim": data_inicio,
            "hora": hora or "consultar sessão",
            "ate": None,
            "local": "Estação Net Cinema",
            "bairro": "Botafogo / Gávea",
            "regiao": "zona-sul",
            "tipo": "cinema",
            "afinidade": 4,
            "link": sub_url,
            "sobre": sobre_final[:320] or "Em cartaz no Estação Net Cinema (Botafogo / Gávea).",
            "origem_data": "oficial",
            "leitura_indireta": False,
        })
    return evs


def _extrair_sala_cecilia_detalhes(html, base_url, padrao, hoje_iso=None):
    """Adapter leve para Sala Cecília Meireles: segue até 8 links (.jet-listing-grid__item a ou /programacao/<slug>/)."""
    soup = _limpar_soup_navegacao(BeautifulSoup(html, "html.parser"))
    evs = _extrair_json_ld_eventos(soup, base_url, padrao)
    u = urllib.parse.urlparse(base_url)
    candidatos = soup.select(".jet-listing-grid__item a[href]")
    if not candidatos:
        candidatos = [
            a for a in soup.find_all("a", href=True)
            if "/programacao/" in a["href"] and a["href"].rstrip("/") != base_url.rstrip("/")
        ]
    links = []
    for a in candidatos:
        href = a["href"].strip()
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        if any(q in href.lower() for q in ("?filtro=", "?filter=", "#")):
            continue
        txt = re.sub(r"\s+", " ", a.get_text()).strip()
        if href not in [x[0] for x in links]:
            links.append((href, txt))
        if len(links) >= 8:
            break

    hoje = hoje_iso or datetime.date.today().isoformat()
    for sub_url, fallback_tit in links:
        st, sub_html = http_get_status(sub_url, timeout=8)
        if st != 200:
            continue
        sub_soup = _limpar_soup_navegacao(BeautifulSoup(sub_html, "html.parser"))
        sub_json = _extrair_json_ld_eventos(sub_soup, sub_url, padrao)
        if sub_json:
            for item in sub_json:
                if item.get("fim") and str(item["fim"])[:10] < hoje:
                    continue
                item["tipo"] = "erudita"
                item["regiao"] = "centro"
                item["afinidade"] = 3
                evs.append(item)
            continue
        h_tit = None
        for h in sub_soup.find_all(["h1", "h2"]):
            ht = re.sub(r"\s+", " ", h.get_text()).strip()
            if ht and norm_texto(ht) not in ("funarj", "sala cecilia meireles", "r", "menu", "programacao"):
                h_tit = ht
                break
        tit = h_tit or fallback_tit
        if not tit or _titulo_eh_lixo(tit, sub_url) or _eh_aviso_editorial(tit):
            continue
        main_el = sub_soup.find("main") or sub_soup.find("article") or sub_soup
        corpo = re.sub(r"\s+", " ", main_el.get_text(" ")).strip()
        dt_iso, hora = _extrair_datas_horas_texto(corpo[:1200])
        if dt_iso and dt_iso < hoje:
            continue
        evs.append({
            "titulo": tit[:120],
            "inicio": dt_iso,
            "fim": dt_iso,
            "hora": hora or "a confirmar",
            "ate": None,
            "local": "Sala Cecília Meireles",
            "bairro": "Lapa",
            "regiao": "centro",
            "tipo": "erudita",
            "afinidade": 3,
            "link": sub_url,
            "sobre": corpo[:280],
            "origem_data": "oficial",
            "leitura_indireta": False,
        })
    return evs


def _extrair_osb_elementor(soup, base_url, padrao, hoje_iso=None):
    """Fallback leve Elementor para OSB (osb.com.br/programacao/), pareando títulos e widgets irmãos de data/local."""
    hoje = hoje_iso or datetime.date.today().isoformat()
    widgets = soup.select(".elementor-widget-heading, .elementor-widget-theme-post-title")
    evs = []
    vistas = set()
    skip_titles = {
        "agenda completa", "a orquestra que toca o brasil", "programa", "sobre",
        "temporada", "conheca", "saiba mais", "ingressos", "menu",
    }
    i = 0
    while i < len(widgets):
        w = widgets[i]
        h = w.find(["h1", "h2", "h3", "h4"])
        if not h:
            i += 1
            continue
        tit = re.sub(r"\s+", " ", h.get_text()).strip()
        nt = norm_texto(tit)
        if not tit or nt in skip_titles or len(tit) < 8 or _titulo_eh_lixo(tit, base_url):
            i += 1
            continue
        dt_iso = None
        hora = None
        local = padrao["nome"]
        for j in range(i + 1, min(i + 4, len(widgets))):
            txt_j = re.sub(r"\s+", " ", widgets[j].get_text(" ")).strip()
            if not dt_iso:
                d_c, h_c = _extrair_datas_horas_texto(txt_j)
                if d_c:
                    dt_iso, hora = d_c, h_c
                    continue
            if dt_iso and any(v in norm_texto(txt_j) for v in ("cidade das artes", "theatro municipal", "sala cecilia", "teatro", "centro", "grande sala")):
                local = txt_j[:80]
                break
        if dt_iso and dt_iso >= hoje and nt not in vistas:
            vistas.add(nt)
            a_el = w.find("a", href=True)
            href = a_el["href"] if a_el else base_url
            evs.append({
                "titulo": tit[:120],
                "inicio": dt_iso,
                "fim": dt_iso,
                "hora": hora or "20h",
                "ate": None,
                "local": local,
                "bairro": padrao["bairro"],
                "regiao": norm_regiao(padrao["regiao"], padrao["bairro"], local),
                "tipo": "erudita",
                "afinidade": 3,
                "link": href,
                "sobre": f"Programação da {padrao['nome']} — {local}.",
                "origem_data": "oficial",
                "leitura_indireta": False,
            })
        i += 1
    return evs


def _extrair_ssr_generico(soup, base_url, padrao, hoje_iso=None):
    _limpar_soup_navegacao(soup)
    hoje = hoje_iso or datetime.date.today().isoformat()
    evs = []
    urls_vistas = set()
    u = urllib.parse.urlparse(base_url)
    for tag in soup.find_all(["article", "li", "div", "a"]):
        txt = re.sub(r"\s+", " ", tag.get_text(" ")).strip()
        if not (20 <= len(txt) <= 200):
            continue
        low = norm_texto(txt)
        if any(s in low for s in ("cookie", "privacidade", "newsletter", "cadastre", "login", "todos os direitos", "fale conosco", "acessibilidade", "politica de")):
            continue
        dt_ini, dt_fim, hora = _extrair_intervalo_datas_texto(txt, hoje_iso=hoje)
        # Exige pelo menos data real extraída no texto e prioriza eventos futuros (não conta passados)
        if not dt_ini or (dt_fim and dt_fim < hoje):
            continue
        h_el = tag.find(["h2", "h3", "h4", "strong"]) if tag.name != "a" else tag
        tit = _deduplicar_titulo_repetido(
            _normalizar_espacos_camelcase(re.sub(r"\s+", " ", h_el.get_text()).strip() if h_el else txt[:90])
        )
        a_el = tag if tag.name == "a" else tag.find("a", href=True)
        href = (a_el.get("href") if a_el else None) or base_url
        if href.startswith("/"):
            href = f"{u.scheme}://{u.netloc}{href}"
        if not href.startswith("http"):
            href = base_url
        local_limpo = _limpar_local_nome(padrao["nome"])
        if (
            _titulo_eh_lixo(tit, href)
            or _eh_aviso_editorial(tit)
            or _eh_aviso_editorial(txt)
            or _eh_noticia_clipping(href, txt)
            or _evento_fora_do_rio(f"{tit} {txt}", local_limpo)
            or _eh_evento_comercial_evitar(tit, txt, local_limpo, local_limpo)
        ):
            continue
        if href != base_url and href in urls_vistas:
            continue
        if any(norm_texto(e["titulo"]) == norm_texto(tit) for e in evs):
            continue
        urls_vistas.add(href)
        tipo_inf, reg_inf = _inferir_tipo_e_regiao_evento(tit, txt, local_limpo, padrao)
        evs.append({
            "titulo": tit[:120],
            "inicio": dt_ini,
            "fim": dt_fim or dt_ini,
            "hora": hora,
            "ate": None,
            "local": local_limpo,
            "bairro": padrao["bairro"],
            "regiao": reg_inf,
            "tipo": tipo_inf,
            "link": href,
            "sobre": f"Programação em {local_limpo} ({padrao['bairro']}).",
            "origem_data": padrao["origem_data"],
            "leitura_indireta": padrao.get("leitura_indireta", False),
        })
        if len(evs) >= 12:
            break
    return evs


def _calcular_afinidade_inteligente(ev, perfil=None):
    """
    Calcula afinidade (1–5) combinando sinais diretos de gosto e afinidade transferida
    entre categorias culturais, sem descartar boa cultura geral por falta de sinal.
    Retorna (afinidade, motivo_porque).
    """
    tipo = str(ev.get("tipo") or "outros").lower()
    local_n = norm_texto(ev.get("local") or "")
    tit_n = norm_texto(ev.get("titulo") or "")
    sobre_n = norm_texto(ev.get("sobre") or "")
    blob = f"{tit_n} {sobre_n} {local_n}"

    # 1. Música: sinais diretos de rock alternativo/indie/pós-punk e casas independentes
    casas_musica_alta = ("audio rebel", "estudio hanoi", "circo voador", "garage grindhouse", "teatro rival")
    termos_musica_alta = (
        "indie", "art rock", "post punk", "pos punk", "shoegaze", "darkwave",
        "psych", "psicodelic", "prog", "progressivo", "alt rock", "alternativ",
        "new wave", "synthpop", "experimental", "noise", "dream pop",
    )
    if tipo == "musica":
        if any(t in blob for t in termos_musica_alta) or any(c in local_n for c in casas_musica_alta):
            return 5 if (any(t in blob for t in termos_musica_alta) and any(c in local_n for c in casas_musica_alta)) else 4, (
                f"Alta afinidade musical: cena independente/alternativa em {ev.get('local') or 'casa do circuito'}."
            )

    # 2. Cinema: sinais diretos de cinema autoral, sci-fi, cult, retrospectiva, mostra
    salas_cinema_alta = ("estacao", "ccbb", "odeon", "ccjf", "ims")
    termos_cinema_alta = (
        "arthouse", "autoral", "sci fi", "ficcao cientifica", "cult", "retrospectiva",
        "cineclube", "mostra", "ciclo", "restaurad", "classico", "diretor",
    )
    if tipo == "cinema":
        if any(t in blob for t in termos_cinema_alta) or any(c in local_n for c in salas_cinema_alta):
            return 5 if (any(t in blob for t in termos_cinema_alta) and any(c in local_n for c in salas_cinema_alta)) else 4, (
                f"Alta afinidade de cinema: curadoria autoral/mostra em {ev.get('local') or 'sala de arte'}."
            )

    # 3. Artes visuais: museus/centros culturais principais do Rio -> 4; ciência/frequência/arquitetura/conceitual -> 5
    museus_rio = (
        "ccbb", "mam", "mar", "museu de arte do rio", "paco imperial", "caixa",
        "sesc", "museu da justica", "casa roberto marinho", "fgv arte",
        "laura alvim", "anita schwartz", "museu da republica", "galeria do lago",
    )
    termos_artes_topo = (
        "ciencia", "cientific", "frequencia", "arquitetura", "conceitual",
        "som e imagem", "paisagem sonora", "instalacao", "fotografia documental",
        "geolog", "tempo e memoria", "tecnologia", "digital",
    )
    if tipo == "artes":
        eh_museu_rio = any(m in local_n for m in museus_rio)
        eh_conceitual = any(t in blob for t in termos_artes_topo)
        if eh_conceitual and eh_museu_rio:
            return 5, f"Afinidade transferida máxima: exposição conceitual/ciência/arquitetura em {ev.get('local')}."
        if eh_conceitual:
            return 5, f"Afinidade transferida máxima: recorte de ciência, frequência, arquitetura ou arte conceitual em {ev.get('local')}."
        if eh_museu_rio:
            return 4, f"Exposição em espaço cultural prioritário do Rio ({ev.get('local')})."

    # 4. Erudita: padrão 3
    if tipo == "erudita":
        return 3, "Seção de música e arte erudita (afinidade padrão 3; programa oficial no Rio)."

    # 5. Cultura geral sem sinal claro -> 3 (nunca descartar boa cultura por falta de sinal)
    return 3, "Sugestão exploratória — marque 'Quero ir' ou 'Não é pra mim' para refinar seu radar."


def _construir_evento_canonico(raw, padrao=None, perfil=None):
    hoje_iso = datetime.date.today().isoformat()
    tipo = raw.get("tipo") or (padrao["tipo"] if padrao else "outros")
    origem_data = raw.get("origem_data") or (padrao["origem_data"] if padrao else "oficial")
    leitura_indireta = bool(raw.get("leitura_indireta"))
    tem_data_real = bool(raw.get("inicio"))
    data_conf = tem_data_real
    if tipo == "erudita" and origem_data not in ("oficial", "venda"):
        data_conf = False

    inicio = raw.get("inicio") or hoje_iso
    fim = raw.get("fim") or inicio
    hora = raw.get("hora") or ("a confirmar" if not data_conf else "")
    ate = raw.get("ate")

    local = _limpar_local_nome(raw.get("local") or (padrao["nome"] if padrao else "Rio de Janeiro"))
    bairro = str(raw.get("bairro") or (padrao["bairro"] if padrao else "")).strip()
    regiao = norm_regiao(raw.get("regiao") or (padrao["regiao"] if padrao else "rio"), bairro, local)

    titulo_limpo = _deduplicar_titulo_repetido(_normalizar_espacos_camelcase(raw["titulo"]))
    ev_ctx = {
        "titulo": titulo_limpo,
        "tipo": tipo,
        "local": local,
        "bairro": bairro,
        "regiao": regiao,
        "sobre": raw.get("sobre") or "",
    }
    af_calc, pq_calc = _calcular_afinidade_inteligente(ev_ctx, perfil=perfil)
    afinidade = int(raw["afinidade"]) if raw.get("afinidade") is not None else af_calc
    porque = raw.get("porque") or pq_calc

    quando_txt = raw.get("quando") or (f"{inicio}" + (f" às {hora}" if hora else ""))
    if not data_conf and "confirmar" not in str(quando_txt).lower():
        quando_txt = f"{quando_txt} (a confirmar em página oficial)"

    fonte_nome = _limpar_local_nome(raw.get("fonte") or (padrao["nome"] if padrao else local))
    if leitura_indireta and "(via " not in fonte_nome and "indireta" not in fonte_nome.lower():
        fonte_nome = f"{fonte_nome} (leitura indireta)"

    sessoes = []
    if inicio:
        ses = {
            "data": inicio,
            "hora": hora or "19h",
            "local": local,
            "bairro": bairro,
            "obs": "Data a confirmar" if not data_conf else ("Leitura indireta" if leitura_indireta else "Programação"),
            "status": "a confirmar" if not data_conf else "disponível",
        }
        if ate:
            ses["ate"] = ate
        sessoes.append(ses)

    ev = {
        "id": slug_id("ev", f"{titulo_limpo}|{local}|{inicio}"),
        "titulo": titulo_limpo,
        "tipo": tipo,
        "local": local,
        "bairro": bairro,
        "cidade": "Rio de Janeiro",
        "regiao": regiao,
        "inicio": inicio,
        "fim": fim,
        "quando": quando_txt,
        "preco": raw.get("preco") or "Consultar bilheteria",
        "afinidade": afinidade,
        "adicionadoEm": hoje_iso,
        "fonte": fonte_nome,
        "link": raw.get("link") or (padrao["url"] if padrao else ""),
        "sobre": raw.get("sobre") or f"{raw['titulo']} em {local}.",
        "porque": porque,
        "origem_data": origem_data,
        "data_confirmada": data_conf,
        "leitura_indireta": leitura_indireta,
        "sessoes": sessoes,
    }
    if raw.get("artistas"):
        ev["artistas"] = list(raw["artistas"])
    return ev


def _eh_ciclo_mostra_ou_festival(ev):
    tit = str(ev.get("titulo", ""))
    if len(re.findall(r"\(\d{1,2}/\d{1,2}\)", tit)) >= 2:
        return False
    dests = ev.get("destaques") or []
    if len(dests) >= 2:
        locais_d = {norm_texto(d.get("local") or (d.get("sessoes") or [{}])[0].get("local") or ev.get("local") or "") for d in dests}
        if len(locais_d) > 1:
            return False
        tits_d = [norm_texto(d.get("titulo", "")) for d in dests]
        if any("exposi" in td for td in tits_d) and not all("exposi" in td for td in tits_d):
            return False
    t = norm_texto(f"{tit} {ev.get('mostra','')}")
    if ev.get("tipo") == "festival":
        return True
    return any(w in t for w in ("ciclo", "mostra", "festival", "retrospectiva", "bienal", "artrio", "feirinha", "temporada"))


_OBS_GENERICOS = {"", "programacao", "data a confirmar", "leitura indireta"}


def _migrar_marcas_e_retorno(retorno, marcas, marcas_em, chave_antiga, novo_id):
    if chave_antiga in retorno and novo_id not in retorno:
        retorno[novo_id] = dict(retorno[chave_antiga])
    mk_old = f"radar:{chave_antiga}"
    mk_new = f"radar:{novo_id}"
    if mk_old in marcas and mk_new not in marcas:
        marcas[mk_new] = marcas[mk_old]
        if mk_old in marcas_em:
            marcas_em[mk_new] = marcas_em[mk_old]


def _titulo_sessao_independente(titulo_pai, sessao):
    tit = str(titulo_pai or "").strip()
    obs = str(sessao.get("obs") or "").strip()
    data = str(sessao.get("data") or "")
    marcadores = re.findall(r"\(\d{1,2}/\d{1,2}\)", tit)
    if len(marcadores) >= 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", data):
        _, mm, dd = data.split("-")
        dd_s = str(int(dd))
        mm_s = str(int(mm))
        alvo_pats = (f"({dd}/{mm})", f"({dd_s}/{mm})", f"({dd}/{mm_s})", f"({dd_s}/{mm_s})")
        partes = [p.strip() for p in re.sub(r"(\(\d{1,2}/\d{1,2}\))(?:\s*,\s*|\s+e\s+)", r"\1\n", tit).splitlines() if p.strip()]
        for idx_p, parte in enumerate(partes):
            if any(pat in parte for pat in alvo_pats):
                limpo = re.sub(r"\s*\(\d{1,2}/\d{1,2}\)\s*", "", parte).strip(" ,;–-")
                if ":" in limpo and ":" in tit and idx_p == 0:
                    limpo = limpo.split(":", 1)[-1].strip()
                if limpo:
                    return limpo
    if norm_texto(obs) not in _OBS_GENERICOS:
        limpo_obs = re.sub(r"^Show(?: especial)? (?:d[oa]s?|de)\s+", "", obs, flags=re.IGNORECASE).strip()
        return limpo_obs or obs
    return tit or obs or "Evento"


def _normalizar_campos_cartao(card):
    if card.get("afinidade") is None:
        card["afinidade"] = 3 if card.get("tipo") == "erudita" else 4
    if "data_confirmada" not in card:
        card["data_confirmada"] = True
    if "leitura_indireta" not in card:
        card["leitura_indireta"] = False
    return card


def normalizar_cartoes_por_evento_e_local(eventos, retorno=None, marcas=None, marcas_em=None):
    """
    Regra 'um cartão por evento e local':
    - Programa em sequência no mesmo local (ciclo, mostra, festival, noite com várias bandas) fica em 1 cartão só.
    - Locais diferentes ou shows sem relação em noites diferentes na mesma casa ficam em cartões separados.
    - Desfaz agrupamentos antigos (cartões guarda-chuva de casas de show com múltiplos `destaques`
      independentes em datas diferentes) e migra `retorno`/`marcas` de `<ev>__<dest>` para `<novo_id>`.
    """
    retorno = retorno if isinstance(retorno, dict) else {}
    marcas = marcas if isinstance(marcas, dict) else {}
    marcas_em = marcas_em if isinstance(marcas_em, dict) else {}

    novos = []
    migrados = 0
    for ev in (eventos or []):
        if not isinstance(ev, dict):
            continue
        ev_copy = dict(ev)
        ev_copy["regiao"] = norm_regiao(ev_copy.get("regiao"), ev_copy.get("bairro", ""), ev_copy.get("local", ""))

        dests = ev_copy.get("destaques") or []
        if not dests or _eh_ciclo_mostra_ou_festival(ev_copy):
            if not dests and not _eh_ciclo_mostra_ou_festival(ev_copy):
                sessoes = ev_copy.get("sessoes") or []
                datas_unicas = {s.get("data") for s in sessoes if s.get("data")}
                obs_unicos = {norm_texto(s.get("obs")) for s in sessoes if norm_texto(s.get("obs")) not in _OBS_GENERICOS}
                n_marcas_data = len(re.findall(r"\(\d{1,2}/\d{1,2}\)", str(ev_copy.get("titulo", ""))))
                eh_pacote_multiplo = len(sessoes) > 1 and len(datas_unicas) > 1 and (n_marcas_data >= 2 or len(obs_unicos) >= 2)
                if eh_pacote_multiplo:
                    for s in sessoes:
                        s_data = s.get("data") or ev_copy.get("inicio")
                        s_local = s.get("local") or ev_copy.get("local") or "Rio de Janeiro"
                        s_bairro = s.get("bairro") or ev_copy.get("bairro") or ""
                        s_reg = norm_regiao(ev_copy.get("regiao"), s_bairro, s_local)
                        tit_s = _titulo_sessao_independente(ev_copy.get("titulo"), s)
                        novo_id = slug_id("ev", f"{tit_s}|{s_local}|{s_data or ''}")
                        _migrar_marcas_e_retorno(retorno, marcas, marcas_em, str(ev_copy.get("id") or ""), novo_id)
                        ctx_norm = norm_texto(f"{tit_s} {s.get('obs', '')}")
                        arts_s = [a for a in (ev_copy.get("artistas") or []) if a and norm_texto(a) in ctx_norm]
                        card = {
                            "id": novo_id,
                            "titulo": tit_s,
                            "tipo": ev_copy.get("tipo") or "musica",
                            "local": s_local,
                            "bairro": s_bairro,
                            "cidade": ev_copy.get("cidade") or "Rio de Janeiro",
                            "regiao": s_reg,
                            "inicio": s_data,
                            "fim": s_data,
                            "quando": (f"{s_data} às {s.get('hora')}" if s_data and s.get("hora") else (s_data or ev_copy.get("quando", ""))),
                            "preco": ev_copy.get("preco") or "Consultar",
                            "afinidade": ev_copy.get("afinidade") or 4,
                            "adicionadoEm": ev_copy.get("adicionadoEm") or "",
                            "fonte": ev_copy.get("fonte") or s_local,
                            "link": s.get("link") or ev_copy.get("link") or "",
                            "sobre": ev_copy.get("sobre") or "",
                            "porque": s.get("obs") or ev_copy.get("porque") or "",
                            "artistas": arts_s,
                            "sessoes": [s],
                            "origem_data": ev_copy.get("origem_data", "oficial"),
                            "data_confirmada": ev_copy.get("data_confirmada", True),
                            "leitura_indireta": ev_copy.get("leitura_indireta", False),
                        }
                        if ev_copy.get("trailer"):
                            card["trailer"] = ev_copy["trailer"]
                        if ev_copy.get("trailer_url"):
                            card["trailer_url"] = ev_copy["trailer_url"]
                        novos.append(_normalizar_campos_cartao(card))
                    migrados += 1
                    continue
            if len(dests) == 1 and not ev_copy.get("sessoes") and dests[0].get("sessoes"):
                ev_copy["sessoes"] = dests[0]["sessoes"]
                if not ev_copy.get("artistas") and dests[0].get("artistas"):
                    ev_copy["artistas"] = dests[0]["artistas"]
            novos.append(_normalizar_campos_cartao(ev_copy))
            continue

        # Checa se há múltiplos destaques ou um único destaque com múltiplas sessões em datas independentes
        locais_dest = {norm_texto(d.get("local") or ev_copy.get("local")) for d in dests if d.get("local") or ev_copy.get("local")}
        datas_dest = {s.get("data") for d in dests for s in (d.get("sessoes") or []) if s.get("data")}

        precisa_desmembrar = len(locais_dest) > 1 or len(datas_dest) > 1 or len(dests) > 1
        if not precisa_desmembrar:
            if len(dests) == 1 and not ev_copy.get("sessoes") and dests[0].get("sessoes"):
                ev_copy["sessoes"] = dests[0]["sessoes"]
                if not ev_copy.get("artistas") and dests[0].get("artistas"):
                    ev_copy["artistas"] = dests[0]["artistas"]
            novos.append(_normalizar_campos_cartao(ev_copy))
            continue

        # Desmembrar cada destaque em seu próprio cartão
        for d in dests:
            ss = d.get("sessoes") or []
            datas_s = sorted(s.get("data") for s in ss if s.get("data"))
            d_ini = datas_s[0] if datas_s else ev_copy.get("inicio")
            d_fim = datas_s[-1] if datas_s else ev_copy.get("fim")
            if ev_copy.get("fim") and d_fim and str(ev_copy["fim"]) > str(d_fim):
                if any(any(tok in norm_texto(s.get("obs")) for tok in ("abertura", "ate ")) for s in ss):
                    d_fim = ev_copy["fim"]
            d_local = d.get("local") or ev_copy.get("local") or "Rio de Janeiro"
            d_bairro = (ss[0].get("bairro") if ss else None) or ev_copy.get("bairro") or ""
            d_reg = norm_regiao(ev_copy.get("regiao"), d_bairro, d_local)
            d_tit = d.get("titulo") or ev_copy.get("titulo")
            d_tipo = "artes" if norm_texto(d_tit).startswith("exposi") else (d.get("tipo") or ev_copy.get("tipo") or "musica")
            novo_id = slug_id("ev", f"{d_tit}|{d_local}|{d_ini or ''}")

            antiga_chave = f"{ev_copy.get('id')}__{d.get('id')}"
            _migrar_marcas_e_retorno(retorno, marcas, marcas_em, antiga_chave, novo_id)

            card = {
                "id": novo_id,
                "titulo": d_tit,
                "tipo": d_tipo,
                "local": d_local,
                "bairro": d_bairro,
                "cidade": ev_copy.get("cidade") or "Rio de Janeiro",
                "regiao": d_reg,
                "inicio": d_ini,
                "fim": d_fim,
                "quando": d.get("temporada") or (f"{d_ini}" + (f" às {ss[0].get('hora')}" if ss and ss[0].get("hora") else "")) or ev_copy.get("quando", ""),
                "preco": d.get("preco") or ev_copy.get("preco") or "Consultar",
                "afinidade": d.get("afinidade") or ev_copy.get("afinidade") or 4,
                "adicionadoEm": d.get("adicionadoEm") or ev_copy.get("adicionadoEm") or "",
                "fonte": ev_copy.get("fonte") or d_local,
                "link": d.get("link") or ev_copy.get("link") or "",
                "sobre": d.get("sobre") or ev_copy.get("sobre") or "",
                "porque": d.get("porque") or ev_copy.get("porque") or "",
                "artistas": d.get("artistas") or ev_copy.get("artistas") or [],
                "sessoes": ss,
                "origem_data": ev_copy.get("origem_data", "oficial"),
                "data_confirmada": ev_copy.get("data_confirmada", True),
                "leitura_indireta": ev_copy.get("leitura_indireta", False),
            }
            if d.get("trailer") or ev_copy.get("trailer"):
                card["trailer"] = d.get("trailer") or ev_copy.get("trailer")
            if d.get("trailer_url") or ev_copy.get("trailer_url"):
                card["trailer_url"] = d.get("trailer_url") or ev_copy.get("trailer_url")
            if d.get("reviews"):
                card["reviews"] = d["reviews"]
            novos.append(_normalizar_campos_cartao(card))
        migrados += 1

    # Deduplicar por (titulo normalizado + local normalizado + inicio) e por URL específica
    vistos = {}
    urls_especificas = set()
    dedup = []
    for ev in novos:
        u_ev = str(ev.get("link") or "").split("#")[0].rstrip("/")
        eh_url_especifica = (
            u_ev.startswith("http")
            and u_ev.count("/") >= 4
            and "?q=" not in u_ev
            and not any(u_ev.lower().endswith(sfx) for sfx in ("/agenda", "/programacao", "/eventos", "/calendario"))
        )
        if eh_url_especifica and u_ev in urls_especificas:
            continue
        chave = (norm_texto(ev.get("titulo")), norm_texto(ev.get("local")).split(",")[0].strip(), str(ev.get("inicio") or ""))
        if chave in vistos:
            existente = vistos[chave]
            exist_ss = existente.setdefault("sessoes", [])
            for s in (ev.get("sessoes") or []):
                if s not in exist_ss:
                    exist_ss.append(s)
            continue
        if eh_url_especifica:
            urls_especificas.add(u_ev)
        vistos[chave] = ev
        dedup.append(ev)

    return dedup, migrados


def _janela_fim_de_semana(hoje=None):
    hoje = hoje or datetime.date.today()
    w = hoje.weekday()  # 0=Seg .. 4=Sex, 5=Sab, 6=Dom
    if w == 6:
        return hoje, hoje
    if w == 5:
        return hoje, hoje + datetime.timedelta(days=1)
    sexta = hoje + datetime.timedelta(days=(4 - w))
    return sexta, sexta + datetime.timedelta(days=2)


def _evento_no_fds(ev, fds_ini, fds_fim):
    ini_s = str(ev.get("inicio") or "")[:10]
    fim_s = str(ev.get("fim") or ini_s)[:10]
    if fim_s and fim_s < fds_ini.isoformat():
        return False
    if ini_s and ini_s > fds_fim.isoformat():
        return False
    ss = list(ev.get("sessoes") or [])
    for d in (ev.get("destaques") or []):
        ss.extend(d.get("sessoes") or [])
    if ss:
        return any(fds_ini.isoformat() <= str(s.get("data") or "")[:10] <= fds_fim.isoformat() for s in ss)
    return True


def avaliar_meta_fds(eventos, hoje=None):
    fds_ini, fds_fim = _janela_fim_de_semana(hoje)
    no_fds = [e for e in eventos if e.get("data_confirmada", True) and _evento_no_fds(e, fds_ini, fds_fim)]
    prioritarios = [e for e in no_fds if e.get("regiao") in ("tijuca", "zona-sul", "centro")]
    total = len(no_fds)
    motivo = ""
    if total < 15:
        motivo = (
            f"Fim de semana ({fds_ini.isoformat()} a {fds_fim.isoformat()}) ficou com {total} itens "
            f"(abaixo da meta de 15; {len(prioritarios)} em Tijuca/Zona Sul/Centro) devido ao alcance das fontes abertas nesta rodada."
        )
    return {
        "alvo": 15,
        "encontrados": total,
        "prioritarios_centro_zs_tijuca": len(prioritarios),
        "janela": [fds_ini.isoformat(), fds_fim.isoformat()],
        "atingida": total >= 15,
        "motivo_abaixo": motivo,
    }


def _tokens_descarte_do_leitor(perfil, retorno, notas):
    evitar = []
    if isinstance(perfil, dict):
        ev = perfil.get("evitar") or []
        itens = ev if isinstance(ev, list) else [ev]
        for entry in itens:
            for parte in re.split(r"[,;]", str(entry or "")):
                tok = norm_texto(parte)
                if len(tok) < 3:
                    continue
                # Ignora frases descritivas longas (prosa editorial em vez de token curto)
                if len(tok) > 36 or len(tok.split()) >= 5:
                    continue
                evitar.append(tok)

    # Notas do leitor com descarte explícito ("menos X", "evitar X", "não quero X", "descartar X")
    for n in (notas or []):
        txt = str((n or {}).get("texto") or "")
        for m in re.finditer(r"(?:evitar|menos|descartar|n[aã]o quero|fora)\s+([^;,.]+)", txt, flags=re.I):
            tok = norm_texto(m.group(1))
            if 3 <= len(tok) <= 36 and len(tok.split()) < 5:
                evitar.append(tok)

    nao_ids = {k for k, v in (retorno or {}).items() if isinstance(v, dict) and v.get("decisao") == "nao"}
    return set(evitar), nao_ids


def _evento_deve_ser_cortado(ev, evitar_tokens, nao_ids):
    if ev.get("id") in nao_ids:
        return True
    blob = norm_texto(f"{ev.get('titulo','')} {ev.get('tipo','')} {ev.get('local','')} {' '.join(ev.get('artistas') or [])}")
    for tok in evitar_tokens:
        if tok and tok in blob:
            return True
    return False


def coletar_fontes_rio_expandido(perfil=None, retorno=None, notas=None, max_por_fonte=8):
    """
    Varre todas as fontes do catálogo expandido (FONTES_RADAR_RIO).
    Registra fontes bloqueadas, fontes HTTP 200 sem eventos em `fontes_sem_dados`,
    e só marca `fontes_ok` quando >= 1 evento válido foi extraído.
    """
    evitar_tokens, nao_ids = _tokens_descarte_do_leitor(perfil, retorno, notas)
    hoje_iso = datetime.date.today().isoformat()
    eventos_brutos = []
    fontes_bloqueadas = []
    fontes_sem_dados = []
    fontes_ok = []

    for nome, url, bairro, regiao, tipo, origem_data, modo in FONTES_RADAR_RIO:
        padrao = {
            "nome": nome,
            "url": url,
            "bairro": bairro,
            "regiao": regiao,
            "tipo": tipo,
            "origem_data": origem_data,
            "leitura_indireta": (modo == "bilheteria_indireta"),
        }
        status, payload = http_get_status(url, timeout=9)
        if status != 200:
            fontes_bloqueadas.append({"nome": nome, "url": url, "motivo": payload or f"HTTP {status}"})
            continue

        achados = []
        if modo == "wp_tribe_events":
            achados = _extrair_artequeacontece_wp(payload, url, padrao, hoje_iso=hoje_iso)
        elif modo == "artrio_agenda":
            achados = _extrair_artrio_agenda(payload, url, padrao, hoje_iso=hoje_iso)
        elif modo == "fgv_arte":
            achados = _extrair_fgv_arte(payload, url, padrao, hoje_iso=hoje_iso)
        elif modo == "rss_eventos":
            achados = _extrair_rss_eventos(payload, url, padrao, hoje_iso=hoje_iso)
        else:
            soup = BeautifulSoup(payload, "html.parser")
            if modo == "ccbb_detalhe":
                achados = _extrair_ccbb_detalhes(payload, url, padrao)
            elif modo == "estacao_detalhe":
                achados = _extrair_estacao_detalhes(payload, url, padrao, hoje_iso=hoje_iso)
            elif modo == "sala_cecilia_detalhe":
                achados = _extrair_sala_cecilia_detalhes(payload, url, padrao, hoje_iso=hoje_iso)
            elif modo == "osb_elementor":
                achados = _extrair_json_ld_eventos(soup, url, padrao)
                if not achados:
                    achados = _extrair_osb_elementor(soup, url, padrao, hoje_iso=hoje_iso)
                if not achados:
                    achados = _extrair_ssr_generico(soup, url, padrao, hoje_iso=hoje_iso)
            else:
                achados = _extrair_json_ld_eventos(soup, url, padrao)
                if not achados:
                    achados = _extrair_ssr_generico(soup, url, padrao, hoje_iso=hoje_iso)

        validos_fonte = 0
        limite_fonte = max(max_por_fonte, 25) if modo in ("artrio_agenda", "wp_tribe_events", "fgv_arte", "ccbb_detalhe") else max_por_fonte
        for raw in achados[:limite_fonte]:
            ev = _construir_evento_canonico(raw, padrao, perfil=perfil)
            if ev.get("fim") and str(ev.get("fim"))[:10] < hoje_iso:
                continue
            if _eh_evento_comercial_evitar(ev.get("titulo", ""), ev.get("sobre", ""), ev.get("local", ""), ev.get("fonte", "")):
                continue
            if not _evento_deve_ser_cortado(ev, evitar_tokens, nao_ids):
                eventos_brutos.append(ev)
                validos_fonte += 1

        if validos_fonte > 0:
            fontes_ok.append(nome)
        else:
            fontes_sem_dados.append({
                "nome": nome,
                "url": url,
                "motivo": "HTTP 200 sem eventos futuros extraídos (shell JS/SPA ou agenda vazia no período)",
            })

    # Se alguma fonte bloqueou, consultar agregadores abertos marcando leitura_indireta=True
    if fontes_bloqueadas:
        for ag_nome, ag_url, ag_tipo, ag_origem in AGREGADORES_ABERTOS:
            st, ag_html = http_get_status(ag_url, timeout=9)
            if st != 200:
                fontes_bloqueadas.append({"nome": ag_nome, "url": ag_url, "motivo": ag_html or f"HTTP {st}"})
                continue
            soup = BeautifulSoup(ag_html, "html.parser")
            padrao_ag = {
                "nome": ag_nome,
                "url": ag_url,
                "bairro": "Rio de Janeiro",
                "regiao": "rio",
                "tipo": ag_tipo,
                "origem_data": ag_origem,
                "leitura_indireta": True,
            }
            achados = _extrair_json_ld_eventos(soup, ag_url, padrao_ag) or _extrair_ssr_generico(soup, ag_url, padrao_ag, hoje_iso=hoje_iso)
            validos_ag = 0
            for raw in achados[:6]:
                loc_raw = str(raw.get("local") or "Rio").strip()
                raw["fonte"] = ag_nome if norm_texto(loc_raw) == norm_texto(ag_nome) else f"{loc_raw} (via {ag_nome})"
                raw["leitura_indireta"] = True
                ev = _construir_evento_canonico(raw, padrao_ag, perfil=perfil)
                if ev.get("fim") and str(ev.get("fim"))[:10] < hoje_iso:
                    continue
                if _eh_evento_comercial_evitar(ev.get("titulo", ""), ev.get("sobre", ""), ev.get("local", ""), ev.get("fonte", "")):
                    continue
                if not _evento_deve_ser_cortado(ev, evitar_tokens, nao_ids):
                    eventos_brutos.append(ev)
                    validos_ag += 1
            if validos_ag > 0:
                fontes_ok.append(ag_nome)
            else:
                fontes_sem_dados.append({
                    "nome": ag_nome,
                    "url": ag_url,
                    "motivo": "HTTP 200 sem eventos futuros extraídos (agregador)",
                })

    return eventos_brutos, fontes_ok, fontes_bloqueadas, fontes_sem_dados


def _key_local(nome):
    return norm_texto(re.sub(r"\([^)]*\)", "", str(nome or "")).split(",")[0])


def _geocodificar_nominatim(nome_local, bairro=""):
    q = ", ".join(p for p in (nome_local, bairro, "Rio de Janeiro", "Brasil") if p)
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({"q": q, "format": "json", "limit": 1})
    req = urllib.request.Request(url, headers=HEADERS_API)
    try:
        with urllib.request.urlopen(req, timeout=6, context=SSL_CTX) as resp:
            arr = json.loads(resp.read().decode("utf-8"))
        if isinstance(arr, list) and arr:
            item = arr[0]
            return {
                "lat": float(item["lat"]),
                "lng": float(item["lon"]),
                "endereco": str(item.get("display_name") or q)[:180],
                "fonte": "OpenStreetMap Nominatim",
            }
    except Exception:
        pass
    return None


def atualizar_coordenadas_locais(db, extra_idas=None, consultar_nominatim=True):
    """
    Garante `db["agenda"]["locais"]` preenchido com todos os locais conhecidos do Rio
    e busca coordenadas via Nominatim para novos locais das idas do Diário.
    """
    ag = db.setdefault("agenda", {})
    locais = ag.setdefault("locais", {})
    if not isinstance(locais, dict):
        locais = {}
        ag["locais"] = locais

    for k, v in LOCAIS_CONHECIDOS_RIO.items():
        if k not in locais:
            locais[k] = dict(v)

    atual = ag.get("atual", {})
    candidatos = list(atual.get("idas") or []) + list(extra_idas or []) + list(atual.get("eventos") or [])
    novos_geo = 0
    for ida in candidatos:
        if not isinstance(ida, dict):
            continue
        nome = str(ida.get("local") or "").split(",")[0].strip()
        k = _key_local(nome)
        if not k or k in locais:
            continue
        # Checar prefix match igual ao frontend (`buscaLocal`)
        if any(k.startswith(lk + " ") or (len(k) > 3 and lk.startswith(k + " ")) for lk in locais):
            continue
        if consultar_nominatim and novos_geo < 5:
            geo = _geocodificar_nominatim(nome, str(ida.get("bairro") or ""))
            if geo:
                locais[k] = geo
                novos_geo += 1
            time.sleep(1.0)
    return locais, novos_geo


def coletar_e_atualizar_agenda(db, preservar_existentes=True):
    """
    Atualiza `db["agenda"]["atual"]["eventos"]` com coleta expandida, normalização
    'um cartão por evento e local', avaliação da meta do fim de semana e locais.
    """
    ag = db.setdefault("agenda", {})
    atual = ag.setdefault("atual", {})
    retorno = atual.setdefault("retorno", {})
    perfil = atual.get("perfil") or {}
    notas = atual.get("notas") or []
    evitar_tokens, nao_ids = _tokens_descarte_do_leitor(perfil, retorno, notas)

    # 1. Normalizar eventos existentes (desmembrando agrupamentos antigos)
    existentes = atual.get("eventos", []) if preservar_existentes else []
    hoje_iso = datetime.date.today().isoformat()
    # Preserva apenas eventos existentes limpos (sem lixo da rodada anterior) e ainda vigentes
    existentes_validos = [
        e for e in existentes
        if (not e.get("fim") or str(e.get("fim"))[:10] >= hoje_iso)
        and not _titulo_eh_lixo(e.get("titulo", ""), e.get("link", ""))
        and not _evento_fora_do_rio(f"{e.get('titulo','')} {e.get('sobre','')} {e.get('local','')}", e.get("fonte", ""))
        and not _eh_evento_comercial_evitar(e.get("titulo", ""), e.get("sobre", ""), e.get("local", ""), e.get("fonte", ""))
        and not _evento_deve_ser_cortado(e, evitar_tokens, nao_ids)
    ]

    # 2. Coletar novos eventos das fontes expandidas
    coletados, fontes_ok, fontes_bloqueadas, fontes_sem_dados = coletar_fontes_rio_expandido(perfil=perfil, retorno=retorno, notas=notas)

    combinados = existentes_validos + coletados
    eventos_norm, migrados = normalizar_cartoes_por_evento_e_local(combinados, retorno=retorno)
    # Filtrar eventos cujo fim ficou no passado após desmembramento de sub-destaques
    eventos_norm = [
        e for e in eventos_norm
        if (not e.get("fim") or str(e.get("fim"))[:10] >= hoje_iso)
        and not _eh_evento_comercial_evitar(e.get("titulo", ""), e.get("sobre", ""), e.get("local", ""), e.get("fonte", ""))
        and not _evento_deve_ser_cortado(e, evitar_tokens, nao_ids)
    ]

    # 3. Avaliar meta do fim de semana (>= 15 itens Sex-Dom)
    meta_fds = avaliar_meta_fds(eventos_norm)

    atual["eventos"] = eventos_norm
    bloq_nomes = [f["nome"] for f in fontes_bloqueadas[:12]]
    resumo_parts = [
        f"Rodada do Radar: {len(eventos_norm)} eventos ativos ({len(coletados)} coletados de {len(fontes_ok)} fontes com eventos; {len(fontes_sem_dados)} sem dados; {migrados} agrupamentos desmembrados).",
        f"Fim de semana: {meta_fds['encontrados']}/{meta_fds['alvo']} itens (Tijuca/ZS/Centro: {meta_fds['prioritarios_centro_zs_tijuca']}).",
    ]
    if meta_fds["motivo_abaixo"]:
        resumo_parts.append(meta_fds["motivo_abaixo"])
    if bloq_nomes:
        resumo_parts.append("Fontes que não abriram nesta rodada: " + ", ".join(bloq_nomes) + ".")

    atual["rodada"] = {
        "em": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="seconds"),
        "novos": len(coletados),
        "total": len(eventos_norm),
        "fontes_ok": fontes_ok,
        "fontes_sem_dados": fontes_sem_dados,
        "fontes_bloqueadas": fontes_bloqueadas,
        "meta_fds": meta_fds,
        "agrupamentos_desmembrados": migrados,
        "resumo": " ".join(resumo_parts),
    }

    locais, novos_geo = atualizar_coordenadas_locais(db, consultar_nominatim=False)
    return {
        "eventos": len(eventos_norm),
        "coletados": len(coletados),
        "migrados": migrados,
        "meta_fds": meta_fds,
        "fontes_ok": len(fontes_ok),
        "fontes_sem_dados": len(fontes_sem_dados),
        "fontes_bloqueadas": len(fontes_bloqueadas),
        "locais": len(locais),
    }


def extrair_evento_de_url(url, data_sugerida=None, comentario=None):
    """
    Lê uma URL enviada em 'Mandar um evento' e constrói um cartão de evento para a agenda,
    sem marcar 'quero' nem registrar ida no lugar do usuário.
    """
    st, html = http_get_status(url, timeout=12)
    if st != 200:
        return None, f"A página não abriu ({html or st})."

    soup = BeautifulSoup(html, "html.parser")
    u = urllib.parse.urlparse(url)
    host = u.netloc.replace("www.", "")
    padrao = {
        "nome": host,
        "url": url,
        "bairro": "Rio de Janeiro",
        "regiao": "rio",
        "tipo": "outros",
        "origem_data": "venda" if any(d in host for d in ("sympla", "bilheteria", "eventim", "ingresse", "shotgun")) else "oficial",
        "leitura_indireta": False,
    }
    json_evs = _extrair_json_ld_eventos(soup, url, padrao)
    if json_evs:
        raw = json_evs[0]
    else:
        og_tit = soup.find("meta", property="og:title") or soup.find("meta", attrs={"name": "title"})
        og_desc = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
        h1 = soup.find("h1")
        titulo = (og_tit.get("content") if og_tit else None) or (h1.get_text() if h1 else None) or (soup.title.string if soup.title else "")
        titulo = re.sub(r"\s+", " ", str(titulo or "")).strip()
        if len(titulo) < 4:
            return None, "Não encontrei o título do evento na página."
        texto_pag = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
        dt_iso, hora = _extrair_datas_horas_texto(texto_pag)
        desc = (og_desc.get("content") if og_desc else "") or texto_pag[:280]
        blob = norm_texto(f"{titulo} {desc}")
        tipo = "outros"
        if any(w in blob for w in ("sinfon", "orquestra", "recital", "opera", "ópera", "bale", "balé", "camara", "concert")):
            tipo = "erudita"
        elif any(w in blob for w in ("show", "banda", "musica", "rock", "jazz", "turne")):
            tipo = "musica"
        elif any(w in blob for w in ("cinema", "filme", "sessao", "mostra", "cine")):
            tipo = "cinema"
        elif any(w in blob for w in ("exposicao", "galeria", "museu", "arte")):
            tipo = "artes"
        elif any(w in blob for w in ("livro", "lancamento", "feira literaria", "debate", "autor")):
            tipo = "livros"
        elif any(w in blob for w in ("teatro", "peca", "espetaculo", "danca")):
            tipo = "teatro"
        raw = {
            "titulo": titulo[:120],
            "inicio": data_sugerida or dt_iso,
            "fim": data_sugerida or dt_iso,
            "hora": hora,
            "local": host,
            "bairro": "Rio de Janeiro",
            "regiao": "rio",
            "tipo": tipo,
            "link": url,
            "sobre": str(desc)[:320],
            "origem_data": padrao["origem_data"],
            "leitura_indireta": False,
        }

    if data_sugerida and re.match(r"^\d{4}-\d{2}-\d{2}$", str(data_sugerida)):
        raw["inicio"] = data_sugerida
        if not raw.get("fim") or str(raw.get("fim"))[:10] < data_sugerida:
            raw["fim"] = data_sugerida
    ev = _construir_evento_canonico(raw, padrao)
    ev["pedido_usuario"] = True
    if comentario:
        ev["porque"] = f"Enviado pelo leitor: {str(comentario).strip()}"
    return ev, host
