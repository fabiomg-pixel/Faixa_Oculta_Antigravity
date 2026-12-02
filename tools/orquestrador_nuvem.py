#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orquestrador Central de Atualizações da Faixa Oculta (Local & Nuvem).

Coordena na ordem correta todas as rotinas automatizadas:
1. Boletim Diário (Manhã e Noite — Todos os dias via tools/boletim_nuvem.py)
2. Jornais do Dia no Modo Leitor (via tools/processar_jornais_beeper.py --perfil diario)
3. Boletim em Áudio Integral (via tools/gerar_audio_boletim.py)
4. Revista da Semana (Quintas-feiras à noite >= 18h BRT ou Sextas pela manhã)
5. Cultura Mensal: Música, Cinema, Livros e Agenda Rio (Dia 01 de cada mês)
6. Playlists da Agenda Cultural do Rio (Segundas-feiras e Dia 01)
"""

import os
import sys
import json
import datetime
import subprocess


def rodar_script(caminho_script, args=None):
    cmd = [sys.executable, caminho_script] + (args or [])
    print(f"\n>>> Executando: {' '.join(cmd)}")
    res = subprocess.run(cmd)
    if res.returncode != 0:
        print(f"Aviso: {caminho_script} retornou código {res.returncode}")
    return res.returncode == 0


def main():
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    data_iso = agora.strftime("%Y-%m-%d")
    mes_iso = agora.strftime("%Y-%m")
    dia_semana = agora.weekday()  # 0=Seg, 1=Ter, 2=Qua, 3=Qui, 4=Sex, 5=Sáb, 6=Dom
    dia_mes = agora.day
    hora = agora.hour

    forcar = os.environ.get("FORCAR_EXECUCAO", "").strip().lower() in ("1", "true", "sim") or "--forcar" in sys.argv
    extra_args = ["--forcar"] if forcar else []

    print("=================================================================")
    print(f" ORQUESTRADOR FAIXA OCULTA · {data_iso} ({agora.strftime('%H:%M')} BRT)")
    print(f" Dia da semana: {dia_semana} | Dia do mês: {dia_mes} | Forçar: {forcar}")
    print("=================================================================")

    # 1. BOLETIM DIÁRIO (Roda sempre: manhã e noite)
    print("\n[1/6] Verificando Boletim Diário (Notícias Clássicas Nacionais + Internacionais)...")
    rodar_script("tools/boletim_nuvem.py", extra_args)

    # 2. JORNAIS DO DIA NO MODO LEITOR (Roda APÓS o boletim para injetar destaques, editoriais e reportagens na edição criada)
    print("\n[2/6] Processando Jornais do Dia para o Modo Leitor (Beeper / Multi-Caderno + Drive PDF)...")
    rodar_script("tools/processar_jornais_beeper.py", ["--perfil", "diario", "--pages", "64"])

    # 3. ÁUDIO DO BOLETIM DIÁRIO (Gera narração em áudio da edição integral do turno atual)
    print("\n[3/8] Gerando/Verificando Áudio Narrado do Boletim Diário...")
    if 5 <= hora < 17:
        turno_id = data_iso
    elif hora >= 17:
        turno_id = f"{data_iso}-noite"
    else:
        ontem_iso = (agora - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        turno_id = f"{ontem_iso}-noite"
    rodar_script("tools/gerar_audio_boletim.py", ["--dia", turno_id] + extra_args)

    # Carregar banco para verificar se edições semanais/mensais já constam
    try:
        with open("data/revista.json", "r", encoding="utf-8") as f:
            db = json.load(f)
    except Exception as e:
        print(f"Erro ao ler data/revista.json: {e}")
        sys.exit(1)

    # 4. REVISTA DA SEMANA (Quinta à noite >= 18h ou Sexta-feira)
    eh_janela_semanal = (dia_semana == 3 and hora >= 18) or (dia_semana == 4)
    if eh_janela_semanal or forcar:
        print("\n[4/8] Janela da Revista da Semana ativa! Processando revistas semanais e compilação...")
        rodar_script("tools/processar_jornais_beeper.py", ["--perfil", "semana", "--pages", "64"])
        rodar_script("tools/revista_semanal.py", extra_args)
    else:
        print("\n[4/8] Revista da Semana: fora da janela de quinta à noite / sexta (mantendo edição atual).")

    # 5. CULTURA MENSAL (Todo dia 01 do mês ou se o mês atual ainda não existir em edicoes)
    falta_mes_atual = mes_iso not in db.get("edicoes", {})
    if dia_mes == 1 or falta_mes_atual:
        print(f"\n[5/8] Janela da Cultura Mensal ({mes_iso}) ativa! Verificando safra de Música, Cinema, Livros e Agenda...")
        rodar_script("tools/processar_jornais_beeper.py", ["--perfil", "cultura", "--pages", "12"])
        rodar_script("tools/cultura_mensal.py", extra_args)
    else:
        print(f"\n[5/8] Cultura Mensal ({mes_iso}): edição do mês já publicada e íntegra.")

    # 6. PLAYLISTS DA AGENDA DO RIO (Início da semana [segunda-feira] e início do mês [dia 01])
    if dia_semana == 0 or dia_mes == 1 or forcar:
        print("\n[6/8] Atualizando Playlists da Agenda Cultural do Rio (cadência oficial de início de semana/mês)...")
        modo_pl = "forcar" if forcar else "auto"
        rodar_script("tools/atualizar_playlists_agenda.py", ["--modo", modo_pl])
    else:
        print("\n[6/8] Playlists da Agenda: mantendo playlists da semana e do mês atuais.")

    # 7. Padronização e compressão de mídias (capas MD5 <=1000px JPEG progressivo e limpeza de órfãos)
    print("\n[7/9] Otimizando e padronizando capas e mídias (tools/otimizar_midias.py)...")
    rodar_script("tools/otimizar_midias.py")

    # 8. Sincronização garantida de index.html a partir de pagina.html ANTES do Quality Gate
    try:
        with open("pagina.html", "r", encoding="utf-8") as f:
            src = f.read()
        with open("index.html", "w", encoding="utf-8") as f:
            f.write(src)
        print("  [OK] Sincronizado index.html a partir de pagina.html.")
    except Exception as e:
        print(f"Erro ao sincronizar index.html: {e}")
        sys.exit(1)

    # 9. PARTICIONAMENTO DE DADOS V2.1 (Gera data/boot.json <= 150 KB + data/arquivo_index.json + shards)
    print("\n[8/9] Gerando Manifesto de Boot Rápido (data/boot.json), Índice do Arquivo e Shards v2.1...")
    ok_part = rodar_script("tools/particionar_dados_v2.py")
    if not ok_part:
        print("Erro crítico no particionamento de dados v2.1. Abortando.")
        sys.exit(1)

    # 10. QUALITY GATE PRÉ-PUBLICAÇÃO (Valida 100% dos critérios editoriais e estruturais; bloqueia push se reprovado)
    print("\n[9/9] Executando Quality Gate Pré-Publicação (tools/validar_edicao.py)...")
    ok_val = rodar_script("tools/validar_edicao.py")
    if not ok_val:
        print("❌ Quality Gate reprovou a edição atual! Publicação bloqueada para correção.")
        sys.exit(1)

    print("\n=================================================================")
    print(" ORQUESTRAÇÃO CONCLUÍDA COM SUCESSO!")
    print("=================================================================")


if __name__ == "__main__":
    main()
