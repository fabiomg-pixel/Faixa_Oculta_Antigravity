#!/usr/bin/env python3
"""Sentinela Local da Faixa Oculta / Radar Cultural.

Regra de ouro: Execução 100% LOCAL neste computador (sem GitHub Actions remoto).
Executado via launchd no macOS nos horários programados, ao ligar o computador (`RunAtLoad`)
e em verificações periódicas (`StartInterval`) para recuperar qualquer turno perdido caso
o computador estivesse desligado no horário previsto.

Fluxo:
1. Verifica se a edição esperada do turno atual já está publicada no ar (GitHub Pages).
2. Se já estiver no ar: apenas verifica se há novos jornais do dia no Beeper para atualizar e encerra.
3. Se NÃO estiver no ar:
   - Executa a apuração e geração LOCALMENTE com Python + Beeper + Gemini 4 Neon.
   - Monta o site, commita e faz o push para o GitHub Pages.
   - Se houver falha momentânea (ex.: sem rede), aguarda o próximo ciclo local sem disparar nuvem.
"""

import sys
import os
import json
import time
import ssl
import urllib.error
import urllib.request
import datetime
import subprocess

LOCK_FILE = "/tmp/faixaoculta_sentinela.lock"
COOLDOWN_SEGUNDOS = 600  # 10 minutos de intervalo entre tentativas locais
REPO = "fabiomg-pixel/Faixa_Oculta_Antigravity"
WORKFLOW = "atualizar_radar.yml"
SITE_JSON = "https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/data/revista.json"

WORKSPACE_DIR = os.path.expanduser(
    "~/Library/CloudStorage/GoogleDrive-fabiomg@biof.ufrj.br/Meu Drive/Antigravity/Radar Cultural"
)

PYTHON_BIN = "/usr/local/bin/python3"
if not os.path.exists(PYTHON_BIN):
    PYTHON_BIN = sys.executable

GH_BIN = "/opt/homebrew/bin/gh"
if not os.path.exists(GH_BIN):
    GH_BIN = "/usr/local/bin/gh"

GIT_BIN = "/usr/bin/git"


def obter_chave_gemini():
    """Carrega chave priorizando arquivos .env explícitos sobre o ambiente herdado do plist."""
    for env_file in [
        os.path.join(WORKSPACE_DIR, ".env"),
        os.path.expanduser("~/.faixaoculta/.env"),
        os.path.expanduser("~/.env"),
    ]:
        if os.path.exists(env_file):
            try:
                with open(env_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("GEMINI_API_KEY="):
                            val = line.split("=", 1)[1].strip().strip('"').strip("'")
                            if val:
                                return val
            except Exception:
                pass
    return os.environ.get("GEMINI_API_KEY")


def log(msg):
    agora_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{agora_str}] [Sentinela Local] {msg}", flush=True)


def obter_turno_esperado():
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    data_iso = agora.strftime("%Y-%m-%d")
    hora = agora.hour

    # Janela da manhã: verifica a partir das 05h00 até 16h59
    if 5 <= hora < 17:
        return data_iso, "manha"

    # Janela da noite: verifica a partir das 17h00 até 23h59
    if hora >= 17:
        return f"{data_iso}-noite", "noite"

    # Madrugada antes das 05h00: turno da noite anterior
    ontem = (agora - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    return f"{ontem}-noite", "noite"


def _criar_ctx_ssl():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def verificar_site_publicado(doc_id):
    ctx = _criar_ctx_ssl()
    dia_url = f"https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/data/dias/{doc_id}.json"
    req = urllib.request.Request(
        f"{dia_url}?t={int(time.time())}",
        headers={"User-Agent": "FaixaOculta-Sentinela/1.0", "Cache-Control": "no-cache"}
    )
    try:
        with urllib.request.urlopen(req, timeout=12, context=ctx) as r:
            d = json.loads(r.read().decode("utf-8"))
        if not d:
            return False
        j_blk = d.get("jornais") or {}
        tem_jornais = len(j_blk.get("manchetes") or []) >= 8 and j_blk.get("data_edicao") == doc_id[:10]
        return tem_jornais
    except urllib.error.HTTPError as he:
        if he.code == 404:
            return False
        log(f"Aviso HTTP ao consultar GitHub Pages ({he.code}); mantendo verificação pendente.")
        return False
    except Exception as e:
        log(f"Aviso de rede ao consultar GitHub Pages ({e}). Consultando arquivo local de fallback...")
        local_path = os.path.join(WORKSPACE_DIR, "data/revista.json")
        if os.path.exists(local_path):
            try:
                with open(local_path, "r", encoding="utf-8") as f:
                    local_dados = json.load(f)
                d_loc = local_dados.get("dias", {}).get(doc_id)
                if not d_loc:
                    return False
                j_loc = d_loc.get("jornais") or {}
                return len(j_loc.get("manchetes") or []) >= 8 and j_loc.get("data_edicao") == doc_id[:10]
            except Exception:
                pass
        return False


def precisa_reprocessar_jornais_do_dia(doc_id, turno):
    """Atualiza os jornais após chegarem novos PDFs no Beeper (pós-09h) ou se os jornais publicados forem de data anterior."""
    agora_brt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    if turno == "manha" and agora_brt.hour < 9:
        return False
    data_alvo = doc_id[:10]

    # Se a edição publicada herdou jornais de dia anterior (ex.: rodada nuvem ou madrugadora), reprocessar localmente
    local_shard = os.path.join(WORKSPACE_DIR, "data", "dias", f"{doc_id}.json")
    if os.path.exists(local_shard):
        try:
            with open(local_shard, "r", encoding="utf-8") as f:
                shard_d = json.load(f)
            if (shard_d.get("jornais") or {}).get("data_edicao") != data_alvo:
                log(f"Jornais em [{doc_id}] ainda estão com data_edicao anterior ({(shard_d.get('jornais') or {}).get('data_edicao')}). Atualizando...")
                return True
        except Exception:
            pass

    digest_path = os.path.join(WORKSPACE_DIR, "data", "beeper_digest_diario.json")
    db_beeper = os.path.expanduser("~/Library/Application Support/BeeperTexts/index.db")
    if not os.path.exists(digest_path) or not os.path.exists(db_beeper):
        return False
    try:
        with open(digest_path, "r", encoding="utf-8") as f:
            dig = json.load(f)
        if dig.get("data_edicao") != data_alvo:
            return True
        itens = dig.get("itens", [])
        mesma_data = sum(1 for it in itens if str(it.get("data_msg", "")).startswith(data_alvo))
        max_ts_dig = max((int(it.get("timestamp", 0) or 0) for it in itens), default=0)
        if mesma_data >= 7:
            return False

        import sqlite3
        conn = sqlite3.connect(f"file:{db_beeper}?mode=ro", uri=True)
        cur = conn.cursor()
        meia_noite_ms = int(agora_brt.replace(hour=7, minute=30, second=0, microsecond=0).timestamp() * 1000)
        cur.execute(
            "SELECT MAX(timestamp), COUNT(*) FROM mx_room_messages WHERE type='FILE' AND timestamp > ?",
            (meia_noite_ms,),
        )
        row = cur.fetchone()
        conn.close()
        max_ts_beeper = int(row[0] or 0) if row else 0
        novos_hoje = int(row[1] or 0) if row else 0
        if novos_hoje >= 3 and max_ts_beeper > max_ts_dig:
            log(f"Detectados {novos_hoje} novo(s) arquivo(s) pós-07h30 no Beeper (digest tinha {mesma_data} de hoje). Solicitando atualização...")
            return True
    except Exception:
        pass
    return False


def _limpar_estado_git_preso():
    """Destrava eventuais rebases/merges abortados e garante que HEAD esteja na branch main."""
    git_dir = os.path.join(WORKSPACE_DIR, ".git")
    for lock_rel in ("index.lock", "FETCH_HEAD"):
        lock_p = os.path.join(git_dir, lock_rel)
        if os.path.exists(lock_p):
            try:
                os.remove(lock_p)
            except Exception:
                pass
    if os.path.exists(os.path.join(git_dir, "rebase-merge")) or os.path.exists(os.path.join(git_dir, "rebase-apply")):
        log("Destravando rebase git pendente (git rebase --abort)...")
        subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "rebase", "--abort"], capture_output=True, timeout=20)
    if os.path.exists(os.path.join(git_dir, "MERGE_HEAD")):
        log("Destravando merge git pendente (git merge --abort)...")
        subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "merge", "--abort"], capture_output=True, timeout=20)

    br = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True, timeout=15)
    if br.returncode != 0 or br.stdout.strip() != "main":
        log(f"Reposicionando HEAD para branch main (estado anterior: {br.stdout.strip() or 'detached'})...")
        subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "checkout", "main"], capture_output=True, timeout=20)


def sincronizar_repositorio_local():
    """Mantém a pasta local no Google Drive sincronizada com a nuvem sem falhar em divergências."""
    if not os.path.exists(WORKSPACE_DIR):
        return
    try:
        _limpar_estado_git_preso()
        r = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "pull", "--ff-only", "origin", "main"], capture_output=True, timeout=25)
        if r.returncode != 0:
            subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "fetch", "origin", "main"], capture_output=True, timeout=25)
            m = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "merge", "-X", "ours", "origin/main", "--no-edit"], capture_output=True, timeout=25)
            if m.returncode != 0:
                subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "merge", "--abort"], capture_output=True, timeout=15)
    except Exception:
        pass


def ja_executado_recentemente():
    if not os.path.exists(LOCK_FILE):
        return False
    try:
        mtime = os.path.getmtime(LOCK_FILE)
        if time.time() - mtime < COOLDOWN_SEGUNDOS:
            return True
    except Exception:
        pass
    return False


def marcar_execucao():
    try:
        with open(LOCK_FILE, "w") as f:
            f.write(str(time.time()))
    except Exception:
        pass


def executar_localmente(turno):
    """Executa a apuração e publicação localmente no Mac (Prioridade 1 - 'por aqui')."""
    if not os.path.exists(WORKSPACE_DIR):
        log(f"Erro: diretório do projeto não encontrado em {WORKSPACE_DIR}")
        return False

    log(f"Iniciando apuração editorial no Mac ({turno})...")
    marcar_execucao()

    # 1. Sincroniza antes de começar
    sincronizar_repositorio_local()

    # 2. Executa o orquestrador local
    env = os.environ.copy()
    chave = obter_chave_gemini()
    if chave:
        env["GEMINI_API_KEY"] = chave
    env["ROTINA_SOLICITADA"] = "auto"

    script = os.path.join(WORKSPACE_DIR, "tools/orquestrador_nuvem.py")
    cmd = [PYTHON_BIN, script]

    log(f"Executando comando local: {' '.join(cmd)}")
    res = subprocess.run(cmd, cwd=WORKSPACE_DIR, env=env, capture_output=True, text=True, timeout=900)
    if res.returncode != 0:
        log(f"Erro na execução local: {res.stderr.strip() or res.stdout.strip()}")
        return False

    log("Orquestrador local concluiu com sucesso! Commitando e publicando no GitHub Pages...")

    # 3. Git add, commit, sync e push resiliente (nunca deixar detached HEAD nem rebase preso)
    _limpar_estado_git_preso()
    subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "add", "-A", "data/", "index.html", "pagina.html", "audios/", "capas/"], check=False)
    subprocess.run(
        [GIT_BIN, "-C", WORKSPACE_DIR, "commit", "-m", f"Atualização editorial executada localmente no Mac ({turno}) [skip ci]"],
        check=False
    )
    push_res = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "push", "origin", "main"], capture_output=True, text=True, timeout=120)
    if push_res.returncode != 0:
        log("Sincronizando com origin/main antes de reenviar push...")
        _limpar_estado_git_preso()
        subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "fetch", "origin", "main"], capture_output=True, timeout=25)
        rb = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "rebase", "-X", "ours", "origin/main"], capture_output=True, timeout=30)
        if rb.returncode != 0:
            log("Rebase falhou; abortando rebase e aplicando merge seguro (-X ours)...")
            subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "rebase", "--abort"], capture_output=True, timeout=20)
            mg = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "merge", "-X", "ours", "origin/main", "--no-edit"], capture_output=True, timeout=30)
            if mg.returncode != 0:
                subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "merge", "--abort"], capture_output=True, timeout=20)
        push_res = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "push", "origin", "main"], capture_output=True, text=True, timeout=120)

    if push_res.returncode == 0:
        log("SUCESSO: Apuração gerada localmente e enviada ao GitHub Pages com sucesso!")
        return True
    else:
        log(f"Aviso no git push: {push_res.stderr.strip()}")
        return False


def disparar_nuvem():
    """Aciona o GitHub Actions na nuvem (Prioridade 2 - 'se atrasar, roda online')."""
    if not os.path.exists(GH_BIN):
        log(f"Erro: binário gh não encontrado em {GH_BIN}.")
        return False

    cmd = [GH_BIN, "workflow", "run", WORKFLOW, "--repo", REPO]
    log(f"Executando disparo na nuvem: {' '.join(cmd)}")
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode == 0:
        log(f"Sucesso: GitHub Actions disparado na nuvem! Saída: {res.stdout.strip()}")
        marcar_execucao()
        return True
    else:
        log(f"Falha ao disparar GitHub Actions: {res.stderr.strip()}")
        return False


def verificar_boletim_remoto_publicado(doc_id):
    """Retorna True se o boletim do turno já foi publicado (ex.: via GitHub Actions), mesmo com jornais herdados."""
    ctx = _criar_ctx_ssl()
    dia_url = f"https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/data/dias/{doc_id}.json"
    req = urllib.request.Request(
        f"{dia_url}?t={int(time.time())}",
        headers={"User-Agent": "FaixaOculta-Sentinela/1.0", "Cache-Control": "no-cache"}
    )
    try:
        with urllib.request.urlopen(req, timeout=12, context=ctx) as r:
            d = json.loads(r.read().decode("utf-8"))
        return bool(d and len(d.get("notas") or []) >= 18)
    except Exception:
        return False


def executar_apenas_beeper_local(doc_id, turno):
    """Quando o boletim já veio da nuvem, roda apenas a extração local do Beeper + PDFs privados + particionamento + push."""
    db_beeper = os.path.expanduser("~/Library/Application Support/BeeperTexts/index.db")
    if not os.path.exists(db_beeper):
        log("Beeper local indisponível neste computador. Mantendo última edição publicada com aviso de edição antiga.")
        return False

    log(f"Boletim [{doc_id}] já publicado na nuvem. Executando apenas extração local do Beeper...")
    marcar_execucao()
    sincronizar_repositorio_local()

    env = os.environ.copy()
    chave = obter_chave_gemini()
    if chave:
        env["GEMINI_API_KEY"] = chave

    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    eh_janela_semanal = (agora.weekday() == 3 and agora.hour >= 18) or (agora.weekday() == 4)

    etapas = [
        [PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/processar_jornais_beeper.py"), "--perfil", "diario", "--pages", "64"],
    ]
    if eh_janela_semanal:
        etapas.append([PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/processar_jornais_beeper.py"), "--perfil", "semana", "--pages", "64"])
    etapas.extend([
        [PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/sincronizar_pdfs_privados.py")],
        [PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/otimizar_midias.py")],
        [PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/particionar_dados_v2.py")],
        [PYTHON_BIN, os.path.join(WORKSPACE_DIR, "tools/validar_edicao.py")],
    ])

    for cmd in etapas:
        log(f"Executando etapa híbrida: {' '.join(cmd)}")
        r = subprocess.run(cmd, cwd=WORKSPACE_DIR, env=env, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            log(f"Etapa retornou código {r.returncode}: {(r.stderr or r.stdout).strip()[:400]}")
            if cmd[-1].endswith(("particionar_dados_v2.py", "validar_edicao.py")):
                return False

    _limpar_estado_git_preso()
    subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "add", "-A", "data/", "index.html", "pagina.html", "audios/", "capas/"], check=False)
    subprocess.run(
        [GIT_BIN, "-C", WORKSPACE_DIR, "commit", "-m", f"Atualização local dos PDFs do Beeper ({turno}) [skip ci]"],
        check=False
    )
    push_res = subprocess.run([GIT_BIN, "-C", WORKSPACE_DIR, "push", "origin", "main"], capture_output=True, text=True, timeout=120)
    if push_res.returncode == 0:
        log("SUCESSO: PDFs do Beeper atualizados e publicados sem regerar o boletim remoto!")
        return True
    log(f"Aviso no git push (etapa Beeper): {push_res.stderr.strip()}")
    return False


def main():
    doc_id, turno = obter_turno_esperado()
    log(f"Checagem do sentinela: turno atual [{doc_id}] ({turno})...")

    if verificar_site_publicado(doc_id):
        if precisa_reprocessar_jornais_do_dia(doc_id, turno) and not ja_executado_recentemente():
            executar_apenas_beeper_local(doc_id, turno)
            return
        log(f"OK: Edição [{doc_id}] já está publicada e acessível no ar. Nada a fazer.")
        sincronizar_repositorio_local()
        return

    if verificar_boletim_remoto_publicado(doc_id):
        log(f"Boletim [{doc_id}] já está publicado (remoto), mas jornais do Beeper ainda estão pendentes.")
        if ja_executado_recentemente():
            log(f"Execução já solicitada recentemente (cooldown de {COOLDOWN_SEGUNDOS // 60}m). Aguardando conclusão.")
            return
        executar_apenas_beeper_local(doc_id, turno)
        return

    log(f"Edição [{doc_id}] ainda NÃO está no ar.")

    if ja_executado_recentemente():
        log(f"Execução já solicitada recentemente (cooldown de {COOLDOWN_SEGUNDOS // 60}m). Aguardando conclusão.")
        return

    # Execução estritamente local (sem acionamento de GitHub Actions na nuvem)
    log(">> Executando apuração localmente neste computador...")
    sucesso_local = executar_localmente(turno)
    if not sucesso_local:
        log(">> Execução local não concluída neste ciclo (ex.: rede indisponível). Tentará novamente assim que possível no próximo ciclo local.")


if __name__ == "__main__":
    main()
