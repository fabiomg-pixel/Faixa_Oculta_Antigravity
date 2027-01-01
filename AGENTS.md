# Regras do Projeto · Faixa Oculta

Este repositório contém a revista cultural e boletim diário **Faixa Oculta**.
Ao executar tarefas neste repositório, obedeça rigorosamente às diretrizes consolidadas na skill `.agents/skills/faixa-oculta-curadoria/SKILL.md`:

## Regras Críticas Invioláveis:

1. **Zero Capas Sintéticas / Zero Fallbacks Pretos:**
   - Nunca use `fallback_capa_elegante()` nem gere imagens sólidas pretas com texto desenhado via PIL.
   - 100% dos lançamentos, livros, filmes, álbuns, matérias de capa e itens dos "Retratos de Autor" (essenciais e influenciados) DEVEM ter capas oficiais de alta resolução obtidas via Deezer API (música), Wikimedia / Wikipedia API (cinema) ou Open Library / iTunes API (livros).
   - Use User-Agent `FaixaOcultaBot/1.0 (contact@faixaoculta.com)` ao consultar APIs.

2. **Player de Áudio sem Cortes de 30 Segundos & Playlists dos Shows:**
   - O player embed padrão é YouTube Music (`youtube-nocookie.com/embed/...`).
   - A playlist do mês deve ser encadeada em URL real contínua (`watch_videos?video_ids=...`) e a lista na interface deve ficar dentro de um bloco retrátil `<details>`.
   - Inclua sempre botões para abrir nos apps externos (`Spotify ↗` e `YT Music ↗`).
   - **Playlists dos Shows (Cadência Realista Semanal e Mensal):** As playlists dos shows do Rio são atualizadas no **início da semana** (segunda-feira) para a playlist semanal (`semana`) e no **início do mês** (todo dia 01) para a playlist mensal (`trinta`). É proibido alegar na interface atualizações constantes ou 'a cada segunda e quinta'. Versões passadas devem ser arquivadas em `anteriores`.

3. **Integrações de Consumo Cultural:**
   - Cinema: Botão direto para Stremio (`stremio:///detail/movie/...` e web) e JustWatch.
   - Livros: Links para Google Play Livros e Estante Virtual, com editoras e tradutores brasileiros.

4. **Feedback de Gosto Cultural (Sim / Não / Já Aproveitado):**
   - Todos os cartões de Música, Cinema, Livros e Agenda devem exibir os botões de afinidade (`👍 Sim`, `👎 Não`, `✓ Já aproveitado`).

5. **Densidade Editorial e Síntese Plural:**
   - Revista Semanal (rodada na quinta à noite): Síntese de fim de semana densa e plural cruzando 6-8 veículos de diferentes linhas políticas (*Folha, O Globo, g1, BBC Brasil, Poder360, Metrópoles, Valor, EBC*).
   - Cultura Mensal (todo dia 01): Safra completa de Música (35+ álbuns), Cinema (25+ filmes) e Livros (20+ obras).
   - Agenda do Rio: Foco em rock, música independente e cena underground (Botafogo, Estúdio Hanoi, Circo Voador, Tijuca, Centro).
   - Retrato de Autor (Grande Destaque do Mês): Análise aprofundada da trajetória, card da obra em foco com player, catálogo essencial e árvore de influências com explicação conceitual detalhada.

6. **Identidade Visual "Elenco Refinado":**
   - Papel creme impresso, tipografia sóbria e grafite nobre. Sem botões plásticos neon.
   - O banner de capas do topo permanece fixo e visível em todos os filtros.

7. **Prioridade Local:**
   - O sentinela local no Mac tem prioridade para rodar as edições. O GitHub Actions atua como salvaguarda na nuvem.

8. **Boletim em Áudio das Notícias do Dia:**
   - Todo boletim diário deve contar com transcrição em áudio narrado (`tools/gerar_audio_boletim.py`), disponibilizado via player embutido no card `.d-audio-card` e narração integrada via Web Speech API.

9. **Varredura Online Obrigatória e Dados 100% Contemporâneos (Anti-Cutoff):**
   - É estritamente proibido utilizar a memória interna estática (cutoff 2024) do modelo de IA para inventar ou reciclar safras culturais contemporâneas.
   - Todo e qualquer filme em cartaz nos cinemas, álbum recém-lançado e livro novo no Brasil DEVE ser apurado através de varredura eficiente online (`tools/varredura_cultural_online.py`, APIs do iTunes, Deezer, Wikipedia e portais de estreias/festivais).
   - Filmes e obras de safras passadas (ex: 2024) devem figurar em seções de acervo/streaming/achados e NUNCA como 'em cartaz ou estreando nos cinemas' em edições de anos posteriores.

10. **Perfil de Interesses e Separação Editorial (Interesse Pessoal vs. Rotina de Trabalho):**
   - O leitor busca a Faixa Oculta pelo seu **interesse pessoal, cívico e cultural**, e **NÃO como extensão de trabalho ou de laboratório**.
   - **No 'Hoje' (Boletim Diário):** Noticiário estritamente **CLÁSSICO DE PRIMEIRA LINHA** (Economia, Política Nacional, Internacional/Geopolítica e Sociedade). É TERMINANTEMENTE PROIBIDO incluir rotinas de trabalho/laboratório (editais de biotérios/compras, feiras universitárias de recrutamento de estudantes, notas departamentais).
   - **Na 'Semana' (Revista da Semana):** Espaço para grandes ensaios reflexivos, ideias, debates de fronteiras do conhecimento e filosofia da ciência como leitura e deleite intelectual de fim de semana.
   - **Música & Cinema (Mensal / Agenda):** Indie rock, pós-punk, vanguarda brasileira, cinema autoral e independente.

11. **Prioridade Editorial, Volume e Condensação Multi-Fonte do Boletim Diário ('Hoje' — Padrão Analítico Superior):**
   - O boletim diário (manhã e noite) DEVE conter obrigatoriamente **AO MENOS 10 NOTÍCIAS DENSAS NACIONAIS + 10 TEMAS INTERNACIONAIS TRADUZIDOS** (20 a 22 blocos por edição), cobrindo Economia dura, Política Nacional, Geopolítica/Diplomacia e Sociedade macro.
   - **Condensação Multi-Fonte Real (Nacional e Internacional):** Priorize cruzar **2 a 6 veículos distintos** sobre o mesmo fato/tema (inclusive no Internacional, agrupando jornais de países diferentes quando cobrirem o mesmo grande evento mundial). No parágrafo de síntese (`texto`), atribua nominalmente números, falas e prazos a cada veículo (`Segundo Valor e Estadão...`, `(BBC / El País)`), registre divergências factuais concretas e assinale negativas/defesas ou lacunas.
   - **Anatomia Analítica Visível no Card e no Leitor:** Toda nota DEVE preencher obrigatoriamente:
     - `como_noticiaram` (e `resumo_visoes`): Comparação nominal de como cada veículo abriu a matéria, quem entrevistou com exclusividade, onde divergem nos números/prazos e o que omitiram.
     - `analise`: Separação explícita do estatuto epistêmico das informações (**`Fato:`**, **`Opinião:`**, **`Bastidor:`**, **`Defesa:`**), apontando o que está comprovado documentalmente e o que falta demonstrar.
     - `por_que_importa`: Impacto concreto e próximo gatilho decisório.
     - `texto_completo` (3 a 4 parágrafos densos) e `aprofundamento` (`contexto` + `o_que_observar`).
     - `fontes`: Cada fonte com `perfil` editorial/ideológico explícito (ex.: `jornal de economia, centro`, `jornal de referência, centro-direita`, `Reino Unido · emissora pública britânica, centro`), `acesso` (`Texto completo aberto.` ou `Acesso restrito a assinantes.`), `enfoque` específico daquela reportagem, `texto_integral` próprio daquele veículo (nunca clonar o texto do cluster inteiro!) e deep-link original (`url`).

12. **Zero Placeholders de Resenha ("O texto completo entra na próxima atualização"):**
   - É estritamente proibido exibir a frase 'O texto completo entra na próxima atualização.' no leitor. 100% dos lançamentos, álbuns, filmes e livros devem ter o array `resenha` com 3 a 4 parágrafos densos de crítica aprofundada, além de ficha técnica, faixas/capítulos e recepção crítica.

13. **Modo Leitor Imersivo com Controles Tipográficos e Temas Contrastantes:**
   - O Modo Leitor (`#texto` e `#leitura`) deve obrigatoriamente fornecer controles interativos de família de fonte (Serifada / Sans-serif / Monospaçada), tamanho de fonte (A- / A+) e tema de contraste (Papel / Escuro / Branco), com preferências salvas em `localStorage`.
   - No tema Escuro, o fundo escuro (`#161513`) DEVE obrigatoriamente vir acompanhado de texto claro e legível (`#EAE5DB`), sendo proibido texto preto invisível. O controle de tamanho deve atuar diretamente sobre os parágrafos (`p`) para surtir efeito imediato.

14. **Navegação Temporal Limpa e Notícias Salvas:**
   - No topo do boletim ("Hoje"), substituir o acúmulo de pílulas/botões de datas por um menu dropdown (`<select>`) elegante com as edições agrupadas por mês via `<optgroup>`, acompanhado do botão `🔖 Notícias salvas` para resgate imediato de artigos marcados para ler depois.

15. **Áudio Completo das Notícias (Narração Integral):**
   - O áudio narrado do boletim (`tools/gerar_audio_boletim.py`) e a síntese de voz integrada DEVEM narrar o texto completo das reportagens (`texto_completo`), proporcionando um jornal falado / podcast aprofundado e completo (~5-8 minutos), sem resumos telegráficos rasos.

16. **Prioridade do Modo Leitor e 2 a 3 Análises Críticas Especializadas:**
   - Ao clicar em notícias ou obras culturais, a plataforma DEVE abrir prioritariamente o Modo Leitor interno antes de qualquer redirecionamento para o site original (o link externo fica acessível dentro do leitor).
   - Todo material de mídia cultural (álbuns, filmes e livros) DEVE carregar 2 a 3 análises críticas aprofundadas extraídas de publicações especializadas (*Pitchfork, The Guardian, RogerEbert.com, The New York Times, Quatro Cinco Um, etc.*), com notas, citações e parágrafos de ensaio crítico.

17. **Equivalência da Mídia Internacional com Tradução Integral e Paridade Mandatória:**
   - O boletim diário (manhã e noite) DEVE incorporar obrigatoriamente um material equivalente de cobertura dos principais veículos da mídia internacional generalista e diplomática (*The New York Times, The Guardian, Financial Times, BBC World News, Le Monde, El País, Al Jazeera*).
   - O piso mínimo obrigatório é de **ao menos 10 notícias de Mídia Nacional + 10 notícias de Mídia Internacional traduzidas na íntegra** (20 a 22 matérias por dia), com o atributo `"escopo": "nacional"` ou `"escopo": "internacional"` em 100% dos itens.
   - Nas caixas/cartões (`.d-nota`) e no Modo Leitor (`#texto`), todo o material internacional DEVE ser traduzido com rigor analítico para o português (título, resumo, texto completo de 3 a 4 parágrafos, pontos centrais e citações), com o título original mantido em `titulo_original`.
   - Os links para consulta externa (`f.url`) DEVEM direcionar obrigatoriamente para a matéria original no idioma de origem (*inglês, francês, espanhol, etc.*) através do deep-link específico do artigo, sendo proibidas URLs genéricas de capa de seção.
   - A interface deve oferecer alternância fluida entre os eixos de apuração (`Todas`, `🇧🇷 Mídia Nacional` e `🌍 Mídia Internacional Traduzida`).

18. **Especificação Detalhada de Bandas nas Pequenas Casas (Agenda Cultural do Rio):**
   - É estritamente proibido cadastrar eventos guarda-chuva ou genéricos sem atrações específicas, bem como omitir turnês e lançamentos relevantes agendados para o dia ou fim de semana.
   - Cada casa de shows da cena alternativa (Audio Rebel, Saloon 79, Estúdio Hanoi, Garage Grindhouse, Circo Voador, Bar Bukowski) DEVE trazer os shows desmembrados em `destaques` com as bandas identificadas em `artistas: ["Banda A", "Banda B"]` (ex.: *Flerte Flamingo com VALLADA na Audio Rebel*, *Ploho no Garage Grindhouse*).
   - 100% das bandas devem estar cadastradas em `agenda.artistas.mapa` (Spotify ID) e `agenda.artistas.youtube` (YouTube ID/Playlist) para permitir execução imediata no player sem cortes de 30 segundos (`Ouvir aqui`) e links diretos para os aplicativos.
   - Cada show deve detalhar data futura real no mês, horários, ingressos, resenha crítica (`porque`) e citações de veículos musicais especializados.

19. **Botão e Diálogo de Convite Compartilhável para Cada Evento:**
   - Todo card de evento (`cardEvento`) e todo show individual (`agDestaques`) DEVE fornecer o botão `✉️ Convidar`.
   - Ao clicar, abre o modal `#dlg-convite` contendo: cabeçalho com selo e chamada de convite, grade prática (Onde com Google Maps, Quando com datas/horas, Ingressos com valores e link de compra), sinopse curatorial, line-up de bandas com player de áudio e links externos, resenha crítica, trailer/vídeo e botões de compartilhamento (Copiar Link com deep link `#convite=<id>`, envio formatado para WhatsApp e compartilhamento nativo).
   - A plataforma DEVE abrir o convite automaticamente caso a página seja acessada com `#convite=<id>` ou `?convite=<id>`.

20. **Veracidade Absoluta e Proibição Terminativa de Invenção de Notícias (Zero Notícias Sintéticas):**
   - É expressamente proibido inventar notícias, simular manchetes de ficção ou utilizar templates/listas estáticas com fatos fictícios ou URLs genéricas de capa (`nytimes.com/world`, `theguardian.com/science`).
   - 100% das notícias (Nacionais e Internacionais) DEVEM ser apuradas diretamente de matérias reais contemporâneas publicadas nos feeds RSS e portais jornalísticos nas últimas 48 horas, preservando o deep-link real do artigo específico (`f.url`).
   - O material internacional deve ter título e corpo traduzidos para o português culto com fidelidade factual estrita ao despacho original, mantendo o título em língua estrangeira em `titulo_original` e a URL externa autêntica.

21. **Revistas Essenciais Permanentes + Integração Nativa com o App Leitor (`https://fabiomg-pixel.github.io/leitor/`):**
   - O Beeper Desktop no macOS atua como fonte primária de jornalismo impresso via SQLite (`~/Library/Application Support/BeeperTexts/index.db`) e API REST (`http://localhost:23373`), arquivando cada edição com nome legível em `Meu Drive/Faixa Oculta PDFs/{Jornais,Revistas}/<data>/` (fora do repositório Git público).
   - **Revistas Essenciais Sempre Presentes:** `semanas[*].revistas.publicacoes` DEVE manter sempre presentes e atualizadas as revistas essenciais mensais, bimestrais, trimestrais e semanais (*Revista piauí*, *The Economist*, *Foreign Affairs*, *Foreign Policy*, *Le Monde Diplomatique Brasil*, *The New Yorker*, *The Atlantic*, *Quatro Cinco Um* e *Pesquisa FAPESP*), com `periodicidade` e `edicao_vigente` preenchidos (`tools/revistas_essenciais.py` e carry-forward automático entre viradas de semana).
   - **Integração Direta com o App Leitor (`fabiomg-pixel.github.io/leitor/` com PDFs reais privados):** Os arquivos PDF originais das edições vigentes (`jornais` e `revistas`) são sincronizados por `tools/sincronizar_pdfs_privados.py` (comprimidos para `< 85 MB` quando necessário) exclusivamente para a branch `pdfs` do repositório privado `fabiomg-pixel/faixa-oculta-estado`, registrando `pdf_privado` (`repo`, `ref`, `path`, `data`) e `pagina_pdf` em cada reportagem/colunista. Na interface pública (`pagina.html`/`index.html`), clicar na capa ou no botão `📄 Abrir PDF no Leitor ↗` abre a **página 1 do PDF real** no app Leitor (`#abrir-pdf=...&pag=1&grande=1`), enquanto o botão `📄 p. X no Leitor ↗` de cada matéria ou colunista abre o **PDF real exatamente naquela página** (`pag=X`). Continua terminantemente proibido comitar arquivos `.pdf` brutos dentro do repositório público (`Faixa_Oculta_Antigravity`).
   - **Sincronização Obrigatória no Fluxo Nativo & Resiliência PyMuPDF:** Sempre execute `python3 tools/sincronizar_pdfs_privados.py` **antes** de `particionar_dados_v2.py` e `validar_edicao.py` (mesmo no fluxo nativo Antigravity, pois `preparar_insumos_agente.py` não o dispara automaticamente). A etapa `rewrite_images` do PyMuPDF deve rodar sobre cópia local e em subprocesso isolado com fallback para rasterização segura, evitando queda por `SIGBUS` (exit 138) em PDFs lidos do Google Drive File Stream. Na interface (`pagina.html`/`index.html`), só exiba o rótulo `no Leitor ↗` quando `urlPdfNoLeitor()` retornar URL válida (i.e. `pdf_privado` presente); caso haja apenas `url_pdf` do Drive, rotule honestamente como `no Drive ↗`.
   - **Análise Multi-Caderno Profunda (Zero Extração Rasa):** A leitura dos PDFs DEVE percorrer todos os cadernos da edição (até 64 páginas nos PDFs vetoriais e amostragem estratégica de até 20 páginas cobrindo capa, editorial, opinião, economia/negócios, mundo e cultura nos PDFs escaneados via OCR), entregando no Modo Leitor (`#texto`):
     1. `panorama_critico` / `resumo_edicao`: radiografia analítica densa da linha editorial, hierarquia de capa e furos exclusivos do impresso;
     2. `editorial` completo + `colunistas` (mapeando os principais colunistas, articulistas e ensaios de opinião da edição com autor, página e tese central);
     3. **7 a 10 `reportagens` aprofundadas** atravessando todos os cadernos internos (4 a 8 parágrafos substanciais em português culto por matéria, com dados, cifras e contrapontos completos);
     4. `jornais.destaques`: 4 a 6 dossiês transversais cruzando como os diferentes jornais impressos do dia enquadraram e divergiram nos temas centrais.

22. **Arquitetura v2.1 de Performance, Higiene de Mídias e Boot Enxuto:**
   - `pagina.html` (e `index.html`) DEVE conter obrigatoriamente o documento HTML5 completo (`<!DOCTYPE html>`, `<html lang="pt-BR">`, `<meta charset="utf-8">`, `<meta name="viewport">` e `[hidden] { display: none !important; }`).
   - **Proibido baixar `data/revista.json` (20 MB) no carregamento normal do site:** O cliente carrega apenas `data/boot.json` (`<= 150 KB`) + o shard da aba ativa (`data/dias/<id>.json`, `data/semanas/<id>.json` ou `data/cultura/<eixo>_<mes>.json`) e `data/arquivo_index.json` sob demanda/idle.
   - **Padronização e Compressão Obrigatória de Mídias (`tools/otimizar_midias.py`):** 100% das capas referenciadas devem estar em `capas/<md5_32_hex>.jpg` (`<= 1000px`, JPEG RGB progressivo, compatível com `safeUrl`). Antes de particionar e validar qualquer edição, execute `python3 tools/otimizar_midias.py` para converter capas novas, comprimir arquivos pesados e arquivar órfãos em `Meu Drive/Faixa Oculta PDFs/`.
   - **Higiene do Git:** Nunca versionar caches internos (`data/cache_traducoes.json`, `data/beeper_digest_*.json`, `data/insumos_agente_rss.json`) nem backups `.zip`. Use sempre `git add -A` nos diretórios publicados (`data/`, `capas/`, `audios/`, `index.html`, `pagina.html`) após validar `Exit Code 0` em `tools/validar_edicao.py`.

23. **Radar Cultural Expandido, Erudita, Cartões por Evento/Local e Ponte Diária (`tools/radar_agenda_rio.py` + `tools/ponte_radar.py`):**
   - **Fontes Ampliadas e Bloqueios Transparentes:** Coleta em Sala Cecília Meireles, Cidade das Artes, Theatro Municipal, OSB, Petrobras Sinfônica, CCBB (páginas individuais), Caixa Cultural (via Bilheteria Digital), Paço Imperial, Casa França-Brasil, Oi Futuro, Parque Lage, MAR, MAM, Laura Alvim, ArtRio, Sympla, Feirinha da Santa Rita, Travessa, Argumento, Blooks, Teatro Rival, Garage Grindhouse, Blue Note, Circo Voador, Sesc, Estação, Cine Odeon e Kinoplex. Sem contornar bloqueios/CAPTCHA: recorre a agregadores abertos (Songkick, Sympla, Bilheteria Digital, Agenda Cultural do Rio) com `leitura_indireta: true` e lista fontes bloqueadas em `rodada.fontes_bloqueadas` e `rodada.resumo`.
   - **Afinidade Baixa Não Corta & Meta FDS:** Eventos com data e local confirmados entram com afinidade 1 ou 2 e justificativa em `porque`. Só saem itens da lista `evitar`, marcados `"nao"` ou descartados nas `notas`. Meta: `>= 15` itens por fim de semana (Sex–Dom) priorizando Tijuca, Zona Sul e Centro (ou explicação no resumo).
   - **Música e Arte Erudita (`tipo: "erudita"`):** Seção e filtro próprios, afinidade padrão 3, datas confirmadas apenas via página oficial ou venda (o resto entra como `"a confirmar"`).
   - **Um Cartão por Evento e Local:** Programas em sequência no mesmo lugar (ciclos, mostras, festivais, noite com várias bandas) ficam em 1 cartão; locais diferentes e shows sem relação em noites diferentes ficam separados, desmembrando agrupamentos antigos e migrando marcações.
   - **Ponte em Todo Boletim da Noite, Mapa, Fotos e "Mandar um evento":** `tools/ponte_radar.py` roda em todo boletim da noite (`--coletar` nas segundas e quintas), processa pedidos de URL (`#ag-pedir` sem marcar `"quero"` nem criar ida), preserva fotos das idas e atualiza coordenadas em `agenda.locais` (Nominatim OSM). Na interface, sessões do dia permanecem visíveis até o horário de término (`ate`/`fim`/`"até Xh"`).

24. **Auditoria Obrigatória por Subagente para Jornais em PDF (Anti-OCR Quebrado & Anti-Fallback):**
   - A saída automática de `tools/processar_jornais_beeper.py` / `tools/extrator_pdf_layout_v2.py` (especialmente quando `status_curadoria == "rascunho_fallback"` ou `FAIXA_SEM_API_EXTERNA=1`) é **apenas rascunho bruto** e **NUNCA** pode ser publicada diretamente sem revisão.
   - **Todo turno diário com jornais** DEVE obrigatoriamente:
     1. Acionar um **subagente de conferência** comparando os textos extraídos com o índice/PDF real (texto vetorial ou imagens das páginas nos PDFs escaneados), eliminando OCR quebrado, glitches Unicode (`Ạ`, `ạ`, `Ị`, `ồ`, `¿`, ligaduras `ﬁ`/`ﬂ`), traduções literais erradas (`Guardian` → `Guardião`, `bread lines` → `arquivos de pão`, `strike` → `greve`, `tenure` → `tortura`, `Al` → `IA`), anúncios/editais/palavras cruzadas/tabelas de preço, títulos truncados ou bylines, duplicações entre `manchete`/`editorial`/`reportagens`/`colunistas`, autores genéricos (`Artigo / Opinião · ...`) e editorias erradas em `destaques`.
     2. Preencher `panorama_critico` (`>= 120–400` chars), marcar claramente PDFs defasados (`edicao_atrasada_confirmada: true` + `nota_data` quando não houver edição mais nova) e gravar o carimbo `jornais.auditoria_subagente = {"status": "aprovado", "verificado_por": "...", "verificado_em": "...", "notas_revisao": "..."}`.
     3. Passar em `python3 tools/auditar_jornais_pdf.py --dia <turno_id> --strict` (integrado a `tools/validar_edicao.py`, `tools/preparar_insumos_agente.py --checar-status` e `tools/orquestrador_nuvem.py`) com Exit Code 0 antes de qualquer commit/push.




