#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gera o áudio narrado (podcast / briefing) do boletim diário de notícias da Faixa Oculta.

Usa edge-tts (voz neural natural pt-BR-AntonioNeural) ou say (macOS) como fallback.
Atualiza data/revista.json com os metadados do áudio.
Uso:
    python3 tools/gerar_audio_boletim.py [--dia YYYY-MM-DD] [--voz pt-BR-AntonioNeural]
"""

import argparse, glob, json, os, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

KOKORO_PYTHON = os.environ.get("KOKORO_PYTHON") or os.path.expanduser("~/.venvs/kokoro/bin/python")
KOKORO_VOICE_DEFAULT = os.environ.get("KOKORO_VOICE", "pm_alex")

MESES = {
    "01": "janeiro", "02": "fevereiro", "03": "março", "04": "abril",
    "05": "maio", "06": "junho", "07": "julho", "08": "agosto",
    "09": "setembro", "10": "outubro", "11": "novembro", "12": "dezembro"
}

def data_por_extenso(dia_str):
    # dia_str pode ser 2026-11-02 ou 2026-11-02-noite
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:-(noite|manha))?$", dia_str)
    if not m:
        return dia_str
    ano, mes, dia, turno = m.groups()
    mes_nome = MESES.get(mes, mes)
    extenso = f"{int(dia)} de {mes_nome} de {ano}"
    if turno == "noite":
        extenso += ", edição da noite"
    return extenso

def montar_roteiro_transcricao(d):
    dia_id = d.get("_id") or d.get("data") or "hoje"
    extenso = data_por_extenso(dia_id)
    
    partes = []
    partes.append(f"Faixa Oculta apresenta: o boletim diário de notícias. Edição de {extenso}.")
    
    if d.get("titulo"):
        partes.append(d["titulo"].strip() + ".")
    
    if d.get("resumo_dia"):
        partes.append(d["resumo_dia"].strip())

    notas_todas = d.get("notas", [])
    notas_nac = [n for n in notas_todas if n.get("escopo") != "internacional" and n.get("pais") != "Internacional"]
    notas_int = [n for n in notas_todas if n.get("escopo") == "internacional" or n.get("pais") == "Internacional" or n.get("titulo_original")]

    if notas_nac:
        partes.append("Iniciamos com o bloco de Mídia Nacional, destacando as pautas estruturais de economia, política, relações internacionais e sociedade no Brasil.")
        for n in notas_nac:
            ed = n.get("editoria", "").strip()
            tit = n.get("titulo", "").strip()
            tc = n.get("texto_completo")
            txt = " ".join(tc[:3]).strip() if isinstance(tc, list) and tc else n.get("texto", "").strip()
            pqi = n.get("por_que_importa", "").strip()
            bloco = []
            if ed: bloco.append(f"{ed}.")
            if tit: bloco.append(f"{tit}.")
            if txt: bloco.append(txt)
            if pqi: bloco.append(f"Por que importa: {pqi}")
            partes.append(" ".join(bloco))

    if notas_int:
        partes.append("Passamos agora ao bloco de Mídia Internacional, com as principais coberturas dos grandes veículos mundiais traduzidas integralmente pela redação da Faixa Oculta.")
        for n in notas_int:
            ed = n.get("editoria", "").strip()
            tit = n.get("titulo", "").strip()
            tc = n.get("texto_completo")
            txt = " ".join(tc[:3]).strip() if isinstance(tc, list) and tc else n.get("texto", "").strip()
            pqi = n.get("por_que_importa", "").strip()
            bloco = []
            if ed: bloco.append(f"{ed}.")
            if tit: bloco.append(f"{tit}.")
            if txt: bloco.append(txt)
            if pqi: bloco.append(f"Por que importa: {pqi}")
            partes.append(" ".join(bloco))
        
    partes.append("Este foi o boletim diário de notícias da Faixa Oculta. Você pode ler todas as reportagens na íntegra no nosso Modo Leitor imersivo, alternando entre os eixos nacional e internacional.")
    return "\n\n".join(partes)

def obter_duracao(audio_path):
    # Tenta afinfo no macOS
    try:
        r = subprocess.run(["afinfo", audio_path], capture_output=True, text=True)
        m = re.search(r"estimated duration:\s*([\d\.]+)\s*sec", r.stdout)
        if m:
            seg = int(float(m.group(1)))
            return f"{seg // 60}:{seg % 60:02d}"
    except Exception:
        pass
    # Fallback ffmpeg
    try:
        r = subprocess.run(["ffmpeg", "-i", audio_path], capture_output=True, text=True)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)", r.stderr)
        if m:
            h, min_, s = map(int, m.groups())
            total = h * 60 + min_
            return f"{total}:{s:02d}"
    except Exception:
        pass
    return "5:00"

def _sintetizar_bloco(idx_b, b_str, saida_mp3, edge_tts_bin, voz):
    """Sintetiza um bloco de texto via edge-tts (com retries) ou fallback macOS say+ffmpeg."""
    b_txt = f"{saida_mp3}.part{idx_b}.txt"
    b_mp3 = f"{saida_mp3}.part{idx_b}.mp3"
    b_aiff = f"{saida_mp3}.part{idx_b}.aiff"
    with open(b_txt, "w", encoding="utf-8") as fb:
        fb.write(b_str)

    try:
        if edge_tts_bin:
            for tentativa in range(3):
                if os.path.exists(b_mp3):
                    os.remove(b_mp3)
                try:
                    rb = subprocess.run(
                        [edge_tts_bin, "--voice", voz, "--rate=+3%", "--file", b_txt, "--write-media", b_mp3],
                        capture_output=True,
                        timeout=120,
                    )
                    if rb.returncode == 0 and os.path.exists(b_mp3) and os.path.getsize(b_mp3) > 2000:
                        return b_mp3
                except Exception:
                    pass
                if tentativa < 2:
                    time.sleep(2)

        if sys.platform == "darwin":
            if os.path.exists(b_mp3):
                os.remove(b_mp3)
            try:
                r1 = subprocess.run(
                    ["say", "-v", "Luciana", "-o", b_aiff, "-f", b_txt],
                    capture_output=True,
                    timeout=90,
                )
                if r1.returncode == 0 and os.path.exists(b_aiff):
                    r2 = subprocess.run(
                        ["ffmpeg", "-y", "-i", b_aiff, "-codec:a", "libmp3lame", "-b:a", "48k", "-ac", "1", b_mp3],
                        capture_output=True,
                        timeout=60,
                    )
                    if r2.returncode == 0 and os.path.exists(b_mp3) and os.path.getsize(b_mp3) > 2000:
                        return b_mp3
            except Exception:
                pass
        return None
    finally:
        for tmp_p in (b_txt, b_aiff):
            if os.path.exists(tmp_p):
                os.remove(tmp_p)


def gerar_audio_kokoro(roteiro_txt, saida_mp3, voz=KOKORO_VOICE_DEFAULT, speed=1.05):
    """Sintetiza o roteiro localmente usando Kokoro-82M (venv ~/.venvs/kokoro) + ffmpeg."""
    if not os.path.exists(KOKORO_PYTHON):
        return False
    tmp_dir = tempfile.mkdtemp(prefix="fo_kokoro_")
    txt_path = os.path.join(tmp_dir, "roteiro.txt")
    wav_path = os.path.join(tmp_dir, "boletim.wav")
    mp3_tmp = os.path.join(tmp_dir, "boletim.mp3")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(roteiro_txt)

    worker_code = f"""
import re, sys, numpy as np, soundfile as sf
from kokoro import KPipeline

with open(sys.argv[1], "r", encoding="utf-8") as f:
    texto = f.read()

pipe = KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M")
voz = {json.dumps(voz)}
speed = {float(speed)}

paragrafos = [p.strip() for p in texto.split("\\n\\n") if p.strip()]
partes = []
silencio_par = np.zeros(int(24000 * 0.35), dtype=np.float32)

for idx, par in enumerate(paragrafos):
    # Limpa marcações Markdown/símbolos que atrapalham a pronúncia
    par_limpo = re.sub(r"[*_`#]+", "", par).strip()
    if not par_limpo:
        continue
    gerados = []
    for _, _, audio in pipe(par_limpo, voice=voz, speed=speed, split_pattern=r"(?<=[.!?])\\s+"):
        if audio is not None and len(audio) > 0:
            gerados.append(audio)
    if gerados:
        partes.extend(gerados)
        partes.append(silencio_par)
    if (idx + 1) % 10 == 0 or idx + 1 == len(paragrafos):
        print(f"  [Kokoro] {{idx + 1}}/{{len(paragrafos)}} parágrafos sintetizados", flush=True)

if not partes:
    sys.exit(2)
completo = np.concatenate(partes)
sf.write(sys.argv[2], completo, 24000)
"""
    try:
        print(f"Gerando áudio localmente com Kokoro-82M (voz: {voz}, speed: {speed})...")
        r = subprocess.run([KOKORO_PYTHON, "-c", worker_code, txt_path, wav_path], timeout=900)
        if r.returncode != 0 or not os.path.exists(wav_path) or os.path.getsize(wav_path) < 10000:
            return False
        r_ff = subprocess.run(
            ["ffmpeg", "-y", "-i", wav_path, "-ar", "24000", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "64k", mp3_tmp],
            capture_output=True,
            timeout=180,
        )
        if r_ff.returncode != 0 or not os.path.exists(mp3_tmp) or os.path.getsize(mp3_tmp) < 5000:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(saida_mp3)), exist_ok=True)
        shutil.copy2(mp3_tmp, saida_mp3)
        return os.path.exists(saida_mp3) and os.path.getsize(saida_mp3) > 5000
    except Exception as e:
        print(f"Aviso: falha no Kokoro-82M ({e}); tentando fallback...")
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def gerar_audio(roteiro_txt, saida_mp3, voz="pt-BR-AntonioNeural", motor="auto", voz_kokoro=KOKORO_VOICE_DEFAULT):
    os.makedirs(os.path.dirname(os.path.abspath(saida_mp3)), exist_ok=True)
    if motor in ("auto", "kokoro") and os.path.exists(KOKORO_PYTHON):
        if gerar_audio_kokoro(roteiro_txt, saida_mp3, voz=voz_kokoro):
            return True
        if motor == "kokoro":
            return False
    tmp_txt = saida_mp3 + ".txt"
    tmp_aiff = saida_mp3 + ".aiff"
    with open(tmp_txt, "w", encoding="utf-8") as f:
        f.write(roteiro_txt)

    edge_tts_bin = None
    for b in ["edge-tts", "/Library/Frameworks/Python.framework/Versions/3.14/bin/edge-tts", "/opt/homebrew/bin/edge-tts", "/usr/local/bin/edge-tts"]:
        if os.path.exists(b) or subprocess.run(["which", b], capture_output=True).returncode == 0:
            edge_tts_bin = b
            break

    blocos_txt = []
    atual = []
    tam_atual = 0
    for par in roteiro_txt.split("\n\n"):
        par = par.strip()
        if not par:
            continue
        if tam_atual + len(par) > 3500 and atual:
            blocos_txt.append("\n\n".join(atual))
            atual = [par]
            tam_atual = len(par)
        else:
            atual.append(par)
            tam_atual += len(par)
    if atual:
        blocos_txt.append("\n\n".join(atual))

    try:
        if edge_tts_bin:
            print(f"Gerando áudio em {len(blocos_txt)} blocos com {edge_tts_bin} (voz: {voz})...")
        elif sys.platform == "darwin":
            print(f"Gerando áudio em {len(blocos_txt)} blocos via macOS say (Luciana)...")
        else:
            return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            partes_mp3 = list(
                pool.map(
                    lambda item: _sintetizar_bloco(item[0], item[1], saida_mp3, edge_tts_bin, voz),
                    enumerate(blocos_txt),
                )
            )

        if partes_mp3 and all(p and os.path.exists(p) for p in partes_mp3):
            with open(saida_mp3, "wb") as fout:
                for p_mp3 in partes_mp3:
                    with open(p_mp3, "rb") as fin:
                        fout.write(fin.read())
            return os.path.exists(saida_mp3) and os.path.getsize(saida_mp3) > 5000
        return False
    finally:
        for pat in (f"{saida_mp3}.part*.txt", f"{saida_mp3}.part*.mp3", f"{saida_mp3}.part*.aiff"):
            for tmp_p in glob.glob(pat):
                if os.path.exists(tmp_p):
                    os.remove(tmp_p)
        for tmp_p in (tmp_txt, tmp_aiff):
            if os.path.exists(tmp_p):
                os.remove(tmp_p)

def main():
    parser = argparse.ArgumentParser(description="Gera áudio do boletim diário")
    parser.add_argument("--dia", default=None, help="ID da data (ex: 2026-11-02)")
    parser.add_argument("--voz", default="pt-BR-AntonioNeural", help="Voz do edge-tts")
    parser.add_argument("--voz-kokoro", default=KOKORO_VOICE_DEFAULT, help="Voz PT-BR do Kokoro-82M (pm_alex, pf_dora, pm_santa)")
    parser.add_argument("--motor", default="auto", choices=["auto", "kokoro", "edge", "say"], help="Motor de síntese de voz")
    parser.add_argument("--forcar", action="store_true", help="Força regeneração do áudio")
    args, _ = parser.parse_known_args()

    json_path = "data/revista.json"
    with open(json_path, "r", encoding="utf-8") as f:
        dados = json.load(f)

    dias = dados.get("dias", {})
    dia_id = args.dia
    if not dia_id:
        # Pega o primeiro dia ou o mais recente
        chaves = sorted(list(dias.keys()), reverse=True)
        dia_id = chaves[0] if chaves else None

    if not dia_id or dia_id not in dias:
        print(f"Dia '{dia_id}' não encontrado em data/revista.json!")
        sys.exit(1)

    dia_dados = dias[dia_id]
    saida = f"audios/boletim_{dia_id}.mp3"
    forcar = args.forcar or os.environ.get("FORCAR_EXECUCAO", "").strip().lower() in ("1", "true", "sim")
    if not forcar and os.path.exists(saida) and os.path.getsize(saida) > 50000 and dia_dados.get("audio") == saida:
        print(f"Áudio para [{dia_id}] já existe em {saida} ({dia_dados.get('audio_duracao', '')}). Nada a fazer.")
        return

    roteiro = montar_roteiro_transcricao(dia_dados)
    
    print(f"=== GERANDO ÁUDIO DO BOLETIM: {dia_id} ===")
    print(f"Roteiro: {len(roteiro.split())} palavras")
    
    sucesso = gerar_audio(roteiro, saida, voz=args.voz, motor=args.motor, voz_kokoro=args.voz_kokoro)
    if not sucesso:
        print(f"Falha ao gerar áudio para {dia_id}")
        sys.exit(1)
        
    dur = obter_duracao(saida)
    tamanho = os.path.getsize(saida)
    print(f"[OK] Áudio gerado: {saida} ({dur}, {tamanho} bytes)")

    # Atualiza dados no JSON
    dia_dados["audio"] = saida
    dia_dados["audio_duracao"] = dur
    dia_dados["audio_tamanho"] = tamanho
    dia_dados["audio_titulo"] = f"Boletim em Áudio · {data_por_extenso(dia_id)}"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

    print("data/revista.json atualizado com metadados do áudio!")

if __name__ == "__main__":
    main()
