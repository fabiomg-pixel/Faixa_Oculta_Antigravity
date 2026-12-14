#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Configura e verifica o cofre criptografado por PIN para sincronização da Faixa Oculta e Leitor.

Gera `data/sync_cofre.json` cifrando o token do GitHub com AES-256-GCM e chave derivada
por PBKDF2-SHA256 (600.000 iterações), permitindo desbloquear novos aparelhos com um PIN curto
sem expor o token em texto claro nem acionar o Secret Scanning do GitHub.
"""

import argparse
import base64
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO_PADRAO = "fabiomg-pixel/faixa-oculta-estado"
COFRE_PADRAO = os.path.join("data", "sync_cofre.json")
ITERACOES = 600_000
TOKEN_RE = re.compile(r"^(github_pat_|ghp_)[A-Za-z0-9_]{20,}$")


def _b64_enc(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64_dec(txt: str) -> bytes:
    return base64.b64decode(txt.encode("ascii"), validate=True)


def cifrar_cofre(token: str, pin: str, repo: str = REPO_PADRAO, iteracoes: int = ITERACOES) -> dict:
    """Cifra o token do GitHub com o PIN informado e retorna o dicionário do cofre."""
    token = (token or "").strip()
    if not TOKEN_RE.match(token):
        raise ValueError("Token inválido: esperado formato github_pat_... ou ghp_...")
    if not isinstance(pin, str) or len(pin) < 6:
        raise ValueError("O PIN precisa ter pelo menos 6 caracteres.")
    if int(iteracoes) < 100_000:
        raise ValueError("Número de iterações PBKDF2 muito baixo (mínimo 100.000).")

    salt = os.urandom(16)
    iv = os.urandom(12)
    chave = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, int(iteracoes), dklen=32)
    payload = json.dumps({"t": token, "r": repo}, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(chave).encrypt(iv, payload, None)

    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iter": int(iteracoes),
        "salt": _b64_enc(salt),
        "iv": _b64_enc(iv),
        "ct": _b64_enc(ct),
        "repo": repo,
        "criado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def decifrar_cofre(cofre: dict, pin: str) -> dict:
    """Decifra um cofre existente usando o PIN e valida o token recuperado."""
    if not isinstance(cofre, dict) or cofre.get("v") != 1:
        raise ValueError("Formato de cofre não suportado.")
    salt = _b64_dec(cofre["salt"])
    iv = _b64_dec(cofre["iv"])
    ct = _b64_dec(cofre["ct"])
    iteracoes = int(cofre.get("iter") or ITERACOES)
    chave = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iteracoes, dklen=32)
    plain = AESGCM(chave).decrypt(iv, ct, None)
    obj = json.loads(plain.decode("utf-8"))
    if not isinstance(obj, dict) or not TOKEN_RE.match(str(obj.get("t") or "")):
        raise ValueError("Conteúdo decifrado não contém um token válido.")
    return obj


def testar_token_github(token: str, repo: str = REPO_PADRAO) -> tuple[bool, str]:
    """Verifica na API do GitHub se o token acessa o repositório privado de estado."""
    url = f"https://api.github.com/repos/{repo}/contents/estado.json"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Bearer {token.strip()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "FaixaOcultaBot/1.0 (contact@faixaoculta.com)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 200:
                return True, "OK"
            return False, f"Resposta inesperada do GitHub: HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            return False, f"GitHub recusou o token (HTTP {err.code}): verifique validade e permissão Contents."
        if err.code == 404:
            return False, f"Repositório ou estado.json não visível pelo token em {repo} (HTTP 404)."
        return False, f"Erro HTTP {err.code} ao consultar o GitHub."
    except urllib.error.URLError as err:
        return False, f"Falha de rede ao consultar o GitHub: {err.reason}"


def _mascarar_token(token: str) -> str:
    if len(token) <= 16:
        return "***"
    return f"{token[:11]}...{token[-4:]}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Gera ou verifica o cofre criptografado por PIN em data/sync_cofre.json."
    )
    parser.add_argument("--saida", default=COFRE_PADRAO, help="Caminho do arquivo JSON do cofre.")
    parser.add_argument("--repo", default=REPO_PADRAO, help="Repositório privado de sincronização.")
    parser.add_argument("--sem-teste", action="store_true", help="Não testa o token na API do GitHub.")
    parser.add_argument("--verificar", action="store_true", help="Testa o PIN contra o cofre existente.")
    args = parser.parse_args()

    if args.verificar:
        if not os.path.exists(args.saida):
            print(f"Cofre não encontrado em {args.saida}.", file=sys.stderr)
            return 1
        with open(args.saida, "r", encoding="utf-8") as fh:
            cofre = json.load(fh)
        pin = getpass.getpass("Digite o PIN para verificar o cofre: ")
        try:
            obj = decifrar_cofre(cofre, pin)
        except Exception:
            print("PIN incorreto ou arquivo corrompido.", file=sys.stderr)
            return 1
        token = obj["t"]
        repo = obj.get("r") or cofre.get("repo") or args.repo
        print(f"PIN válido! Token recuperado: {_mascarar_token(token)} (repo: {repo})")
        if not args.sem_teste:
            ok, msg = testar_token_github(token, repo)
            print(f"Teste no GitHub: {'OK' if ok else 'FALHOU - ' + msg}")
            return 0 if ok else 1
        return 0

    token = getpass.getpass("Token do GitHub (não aparece ao digitar): ").strip()
    if not TOKEN_RE.match(token):
        print("Token inválido. Esperado formato github_pat_... ou ghp_...", file=sys.stderr)
        return 1

    if not args.sem_teste:
        print(f"Testando acesso a {args.repo}...")
        ok, msg = testar_token_github(token, args.repo)
        if not ok:
            print(f"Erro: {msg}", file=sys.stderr)
            return 1
        print("Token aceito pelo GitHub.")

    pin1 = getpass.getpass("Escolha um PIN (mínimo 6 caracteres): ")
    if len(pin1) < 6:
        print("Erro: o PIN precisa ter pelo menos 6 caracteres.", file=sys.stderr)
        return 1
    pin2 = getpass.getpass("Confirme o PIN: ")
    if pin1 != pin2:
        print("Erro: os dois PINs não coincidem.", file=sys.stderr)
        return 1

    cofre = cifrar_cofre(token, pin1, repo=args.repo)
    pasta = os.path.dirname(os.path.abspath(args.saida))
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    with open(args.saida, "w", encoding="utf-8") as fh:
        json.dump(cofre, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    print(f"\nCofre gravado com sucesso em {args.saida}.")
    print("Para publicar no site (seguro para repositório público):")
    print(f'  git add "{args.saida}" && git commit -m "Adiciona cofre criptografado por PIN" && git push')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
