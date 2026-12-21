# Faixa Oculta · App Android Offline (+ Leitor)

APK nativo leve (Kotlin + WebView + WorkManager) que mantém o **Faixa Oculta** e o **app Leitor** funcionando **100% offline** no Android, sem alterar a versão Web no GitHub Pages.

## O que o APK faz

- **Sincronização diária incremental:** lê `data/offline_manifest.json` e baixa apenas os arquivos novos ou alterados (SHA-1).
- **Retenção padrão:**
  - Boletins diários + áudios MP3 + Jornais em PDF: **últimos 3 dias de calendário**
  - Semana vigente (incluindo **Revistas essenciais** e seus PDFs) + **Cultura mensal** (Música, Cinema, Livros) + **Agenda do Rio**
  - **App Leitor** (`index.html`, `vendor/pdf.min.js`, `vendor/pdf.worker.min.js`)
- **PDFs reais offline no Leitor:** ao clicar em qualquer jornal/revista (`Abrir PDF no Leitor ↗` ou `p. X no Leitor ↗`), o APK redireciona para a cópia local do Leitor e entrega o PDF direto do armazenamento interno do celular — mesmo sem internet.
- **Segurança:** o token GitHub (`fo-sync-token`) é configurado **uma única vez** no botão **⚙** dentro do app e salvo via `EncryptedSharedPreferences` no aparelho (nunca é gravado no código ou no Git).
- **Agendamento automático:** sincroniza a cada 12h via `WorkManager` (por padrão, **apenas no Wi-Fi**).

## Como gerar o `.apk` (via GitHub Actions)

1. Faça commit e push das pastas `android-app/`, `.github/workflows/build-android-apk.yml` e `tools/gerar_manifesto_offline.py` para `main`.
2. No GitHub, abra a aba **Actions** → **Build Android APK (Faixa Oculta + Leitor)** → **Run workflow** (ele também roda automaticamente quando `android-app/**` muda).
3. Ao final do build (~2–4 min), baixe o artifact **`faixa-oculta-android-apk`**, descompacte e instale `faixa-oculta-android.apk` no celular Android.

## Como atualizar o manifesto diário

Antes de publicar cada edição no GitHub Pages, rode:

```bash
python3 tools/gerar_manifesto_offline.py
```

Ele gera `data/offline_manifest.json` (leve, ignorado pela versão Web).
