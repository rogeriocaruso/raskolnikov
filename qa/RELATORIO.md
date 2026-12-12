# Relatório de QA — raskolnikov (branch `claude/qa-staging` = `develop`, commit abf1157)

Data: 2026-12-08. Escopo: API Flask + frontend estático. Nenhum código da aplicação foi alterado.

## 1. Resumo

**Ambiente local (reprodução do staging):** PostgreSQL 16 local + `gunicorn "app:create_app('production')" --workers 2`
(mesmo comando do `Procfile`/`railway.toml`), `FLASK_ENV=production`, `SECRET_KEY`/`JWT_SECRET_KEY` aleatórios,
`RAILWAY_ENVIRONMENT_NAME=staging`. Bootstrap via `/criar-admin` + `/rodar-seed` (6 OPOs, 107 EDOTs, 321 setores).
Observação: o cluster Postgres começou em `scratchpad/qa-pg`, mas o diretório pai do scratchpad tem as permissões
redefinidas para `0700` pelo ambiente e o Postgres (usuário `postgres`) abortou (`PANIC: could not open pg_control`);
o cluster foi recriado em `/var/tmp/raskol-qa-pg`. Nada mudou no código testado.

**Resultado:** suíte `qa/` com 625 testes → **146 falham (bugs), 478 passam, 1 pulado** (HSTS só em HTTPS).
Execução repetida 2× no mesmo banco: mesmas falhas (idempotente). UI (Playwright): 19 cenários → **5 falham**.
Os 35 testes existentes em `tests/` passam; `pytest` na raiz continua coletando só `tests/`.

**Coberto:**
- Cada endpoint × perfil (`cet_admin`, `opo`, `edot_coord`, `edot_membro`, anônimo): 401/403, isolamento entre
  OPOs/EDOTs (leitura, listagens com filtros `edot_id`/`opo_id` forjados, escrita cruzada, relatórios, stats) — **o
  isolamento de pacientes/rondas/entrevistas está correto**; falhas de escopo só em usuários e setores.
- Tokens: ausente, lixo, `alg=none`, payload adulterado, expirado (forjado com o segredo local), usuário desativado,
  troca de EDOT.
- Validação: campos faltando, tipos errados, `null`, negativos, floats, listas, strings longas, unicode, HTML,
  NUL, JSON inválido/não-objeto, IDs inexistentes, query params estranhos.
- Fluxos: OPO/EDOT/setor/usuários, ronda (início, paciente vinculado, contagem sugerida novos/acompanhamento,
  encerramento sugerido/editado/parcial/legado, encerrar 2×, paciente em ronda encerrada/de outra EDOT, correção),
  todas as transições de status, arquivamento (todos os status arquiváveis e não arquiváveis), entrevistas
  (autorização/NAF/CIM absoluta, edição, arquivamento), stats e 4 relatórios × 3 formatos com números conferidos
  contra um cenário conhecido, concorrência simples (criação duplicada, encerramento duplo).
- Operacionais `/health`, `/debug`, `/rodar-migracao`, `/rodar-seed`, `/criar-admin`; migração: app iniciado 2×
  no mesmo banco (sem erros, `rodar-migracao` idempotente).
- UI: login de cada perfil, navegação por todas as páginas (sem erros JS/5xx), redirecionamento sem sessão, fluxo
  completo de ronda + paciente + status + encerramento pela interface, XSS armazenado.

**Não coberto / limitações:**
- Staging autenticado (não há credenciais; só a parte pública foi rodada lá — seção 4).
- Expiração "real" de 8h (coberto com token forjado com o segredo local).
- Migração a partir de um schema antigo (só testei boot repetido sobre o schema atual; o caminho SQLite já é coberto
  por `tests/`). Layout mobile e carga/performance não testados.
- Paciente/entrevista "detalhe" (modais de edição) na UI foram cobertos só indiretamente.

## 2. Bugs confirmados (ordenados por severidade)

Preâmbulo dos comandos (local; trocar URL/credenciais):

```bash
B=http://127.0.0.1:8099
tok(){ curl -s -XPOST $B/auth/login -H 'Content-Type: application/json' \
  -d "{\"email\":\"$1\",\"senha\":\"$2\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])'; }
ADM=$(tok admin@cet.gov.br senha123)          # cet_admin
COORD=$(tok qa-coorda1@qa.test <senha>)       # edot_coord da EDOT QA-A1
J='Content-Type: application/json'
```

### CRÍTICO

**C1. `edot_coord` altera senha/nome/ativo e desativa QUALQUER usuário, inclusive `cet_admin` (tomada de conta)**
- Endpoint: `PUT /admin/usuarios/<id>`, `POST /admin/usuarios/<id>/desativar`
- Reprodução:
  ```bash
  curl -s -XPUT $B/admin/usuarios/<id_de_um_cet_admin> -H "Authorization: Bearer $COORD" -H "$J" -d '{"senha":"tomada123"}'
  # → 200; depois: tok <email_do_admin> tomada123 → login como cet_admin
  curl -s -XPOST $B/admin/usuarios/<id_qualquer>/desativar -H "Authorization: Bearer $COORD"   # → 200
  ```
- Esperado: 403 para usuários fora da própria EDOT (e sempre para `cet_admin`/`opo`). Obtido: 200 (também para
  usuários de outra EDOT/OPO).
- Causa: `routes/admin.py:91-123` e `:128-143` — só há verificação de escopo para `perfil == 'opo'`; o ramo
  `edot_coord` não restringe nada. (O `opo` também pode trocar a senha de qualquer membro/coord da sua OPO.)
- Correção: para `edot_coord`, exigir `usuario.edot_id == claims.edot_id` e `usuario.perfil in (edot_coord, edot_membro)`;
  para `opo`, idem por OPO; impedir alteração de `cet_admin` por não-admins.
- Testes: `test_admin.py::test_edot_coord_nao_altera_senha_de_cet_admin` (+4 relacionados).

### ALTO

**A1. XSS armazenado na lista de entrevistas (qualquer `edot_membro` → quem abrir a página, incl. `cet_admin`)**
- Tela: `/entrevista`. `iniciais`, `prontuario`, `diagnostico` e `edot_nome` são inseridos com `innerHTML` sem escape.
- Reprodução: `curl -XPOST $B/entrevistas/ -H "Authorization: Bearer $COORD" -H "$J" -d '{"iniciais":"QA","prontuario":"QA-X1","edot_id":<A1>,"resultado":"naf","diagnostico":"<img src=x onerror=alert(localStorage.edot_token)>"}'`
  e abrir `/entrevista` logado como admin/OPO/membro da EDOT → o script executa (confirmado com Playwright).
- Impacto: o JWT fica em `localStorage`; o atacante obtém o token de um `cet_admin`.
- Causa: `frontend/js/entrevista.js:120-125` (sem `esc()`).
- Correção: usar `esc()` (ou `textContent`) em todos os campos; idealmente montar as linhas com DOM API.

**A2. XSS armazenado via nome do paciente no `onclick` dos botões de status (detalhe da ronda)**
- Tela: `/ronda` → detalhe de ronda aberta. `esc()` não escapa `'` nem `"`, e o nome é interpolado numa string JS
  dentro de atributo `onclick`.
- Reprodução: criar paciente em ronda aberta com `"nome": "QA');alert(1);('"`; abrir o detalhe e clicar
  "Pausar Sedação" → `alert(1)` executa (confirmado com Playwright).
- Causa: `frontend/js/ronda.js:251` (+ `esc()` em `ronda.js:643-646`).
- Correção: não interpolar dados em handlers inline; usar `data-*` + `addEventListener`, e fazer `esc()` escapar
  `'`, `"` também.

**A3. XSS armazenado via `turno` da ronda (lista de rondas e dashboard)**
- `PUT /rounds/<id>` (opo/cet_admin) aceita qualquer `turno` (≤20 chars) e `labelTurno()` devolve o valor cru para
  `innerHTML`.
- Reprodução: `curl -XPUT $B/rounds/<id> -H "Authorization: Bearer $ADM" -H "$J" -d '{"turno":"<style onload=alert(1)>"}'`
  → 200; abrir `/ronda` ou `/dashboard` de qualquer usuário da EDOT → executa (confirmado).
- Causa: `routes/rounds.py:199-203` (sem validação de `turno`), `frontend/js/ronda.js:65`, `frontend/js/dashboard.js:113`.
- Correção: validar `turno in TURNOS` no PUT e escapar a saída de `labelTurno`.

**A4. Token continua válido após desativar o usuário ou trocar sua EDOT/perfil (até 8h)**
- Reprodução: logar como usuário X; admin faz `POST /admin/usuarios/X/desativar`; com o token antigo
  `GET /patients/` → 200, `POST /patients/` → 201; um `cet_admin` desativado ainda cria usuários
  (`POST /admin/usuarios` → 201). Após `PUT /admin/usuarios/X {"edot_id": <outra>}`, o token antigo ainda lê
  pacientes da EDOT anterior.
- Causa: autorização baseada só nos claims do JWT (`routes/*.py` usam `get_jwt()`); só `app.py:_usuario_cet_admin_logado`
  consulta o banco.
- Correção: carregar o usuário do banco a cada requisição (`@jwt.user_lookup_loader` + checar `ativo`) e derivar
  perfil/edot/opo do banco; ou lista de revogação.
- Testes: `test_auth.py::test_token_de_usuario_desativado_perde_acesso`, `::test_token_de_admin_desativado_perde_poderes_de_admin`, `::test_token_reflete_troca_de_edot`.

**A5. Credencial padrão `admin@cet.gov.br` / `senha123` embutida no código**
- `/criar-admin` (aberto enquanto não há `cet_admin`) e `seed.seed()` (chamado por `/rodar-seed`) criam esse
  usuário com senha fixa e nada obriga a trocá-la; se o admin padrão for removido/renomeado, `/rodar-seed` o recria.
- Reprodução (local, após bootstrap): `tok admin@cet.gov.br senha123` → token de `cet_admin`. **Não verificado no
  staging** (sem tentativa de login lá).
- Causa: `app.py:248`, `seed.py:191`.
- Correção: gerar senha aleatória exibida uma vez (ou ler de variável de ambiente) e forçar troca no primeiro login;
  o seed não deve criar usuários.

### MÉDIO

**M1. Servidor não valida transições de status (conhecido) e permite status `arquivado` fora do `/arquivar`**
- `PUT /patients/<id> {"status": X}` aceita qualquer status válido: `sedacao_continua→me_com_doacao`,
  `me_com_doacao→sedacao_continua`, `me_naf→me_com_doacao`, etc. (200). `PUT {"status":"arquivado"}` → 200 com
  `arquivado=false` (paciente "arquivado" que segue ativo e editável). `POST /patients/ {"status":"arquivado"}` → 201.
- Impacto: o funil conta "atingiu o status alguma vez" (`report_utils.contar_pacientes_status`), então saltos/erros
  contaminam permanentemente notificações/doações.
- Causa: `routes/patients.py:144-146` e `:211-212` (só checa pertencimento a `STATUS_PACIENTE`).
- Correção: tabela de transições permitidas no servidor (a mesma de `ronda.js:botoesAtualizacaoStatus`) e excluir
  `arquivado` de criação/PUT.

**M2. Dezenas de entradas inválidas geram HTTP 500 (sem validação de tipo/tamanho/FK)**
Todos reproduzidos com `curl ... -d '<corpo>'`; esperado 400, obtido 500 (stack trace no log):

| Endpoint | Corpos que dão 500 | Causa provável |
|---|---|---|
| `POST /auth/login` | `{"email":123}`, `{"email":null}`, `{"email":["a"]}`, `{"senha":123}`, `[1,2]`, `"texto"` | `routes/auth.py:10-12,18` (`.strip()`/`.get` em não-str/não-dict) |
| `POST /auth/alterar-senha` | `{"nova_senha":12345678}`, `{"senha_atual":123,...}` | `routes/auth.py:46,52` |
| `POST /patients/` | `nome` int/lista, `prontuario` int/dict, `nome` >200, `prontuario` >50, `setor_id` "abc"/inexistente, `causa_morte` dict, corpo `[1,2]`/`"texto"`, criação concorrente duplicada (UniqueViolation) | `routes/patients.py:122-175` |
| `PUT /patients/<id>` | `nome:null`, `nome` >200, `setor_id` "abc"/inexistente, `observacoes` dict | `routes/patients.py:205-228` |
| `GET /patients/` | `?status=%00`, `?search=%00` | NUL em query Postgres, `patients.py:89-98` |
| `POST /rounds/` (cet_admin) | `edot_id` inexistente/"abc"/-1/[1], `setor_id` "abc", `geo_lat`/`geo_lng`/`geo_precisao` não numéricos | `routes/rounds.py:96-118` |
| `POST /rounds/<id>/encerrar` | `potenciais_*` = 10^12, `leitos_visitados` "muitos"/10^12, `geo_lat` "x", `observacoes` dict | `routes/rounds.py:155-178` |
| `PUT /rounds/<id>` | `turno` >20 chars ou `null`, `leitos_visitados` "abc" | `routes/rounds.py:199-209` |
| `POST /entrevistas/` | `tecidos`/`diagnostico`/`local_obito`/`observacoes` = `null`, `idade` "abc"/10^12, `iniciais` >20 ou int, `prontuario` >50, `diagnostico` >200, `data_obito` int, `cim_motivo` int, corpo `[1]` | `routes/entrevistas.py:96-138` (`.strip()` em `None`) |
| `PUT /entrevistas/<id>` | `iniciais` "" ou null, `prontuario` "", `idade` "abc", `iniciais` >20, `data_obito` int | `routes/entrevistas.py:167-176,213` |
| `GET /entrevistas/` | `?page=abc`, `?per_page=abc` | `routes/entrevistas.py:42-43` (`int()` cru) |
| `GET /entrevistas/stats` | `?dias=abc`, `?dias=`, `?dias=1.5` | `routes/entrevistas.py:243` |
| `GET /stats/` | `?dias=99999999` (OverflowError em timedelta) | `routes/stats.py:79`, `routes/report_utils.py:130` |
| `POST /admin/usuarios` | `edot_id`/`opo_id` inexistente ou "abc", `nome` >120, `email` int | `routes/admin.py:59,85` |
| `PUT /admin/usuarios/<id>` | `edot_id` inexistente/"abc", `nome:null` | `routes/admin.py:113-122` |
| `POST /admin/edots` | `opo_id` inexistente/"abc", `nome` >120, `sigla` int | `routes/admin.py:189-194` |
| `POST /admin/setores` | `edot_id` inexistente/"abc", `nome` >100 | `routes/admin.py:248` |

- Correção: camada de validação (ex.: marshmallow/pydantic) ou helpers `int/str` com limites + checagem de existência
  de FKs + `errorhandler(IntegrityError/DataError)` devolvendo 400/409.

**M3. Um texto com `<` ou caractere de controle derruba relatórios inteiros (500)**
- `GET /reports/rondas.pdf` → 500 se alguma ronda do escopo tiver observação `QA-<b>negrito` ou `<para>`;
  `GET /reports/pacientes.pdf` → 500 com paciente `nome="QA-<A"`; `GET /reports/rondas.xlsx` → 500 com
  observação contendo `\x01`. Um único registro de qualquer EDOT quebra o relatório da OPO/CET inteira.
- Causa: `routes/report_utils.py:272` (texto cru em `Paragraph`, que interpreta markup) e `:219` (openpyxl rejeita
  caracteres de controle).
- Correção: `xml.sax.saxutils.escape()` antes do `Paragraph`; remover caracteres de controle no XLSX.

**M4. Injeção de fórmula em XLSX e CSV**
- Ronda com observação `=HYPERLINK("http://evil.example","QA")` vira **fórmula** no XLSX (`<f>` na planilha);
  paciente `nome="=cmd|QA"` sai sem neutralização no CSV.
- Causa: `routes/report_utils.py:219` e `:171`.
- Correção: prefixar com `'` valores iniciados por `= + - @` (e tab/CR) nos dois formatos.

**M5. Setores sem controle de escopo; `setor_id` de outra EDOT aceito**
- `edot_coord` da QA-A2 cria setor na EDOT QA-B1 (outra OPO): `POST /admin/setores {"nome":"x","edot_id":<B1>}` → 201.
- Qualquer usuário lista setores de qualquer EDOT: `GET /admin/setores?edot_id=<outra>` → 200 com dados.
- Paciente e ronda aceitam `setor_id` de outra EDOT (201).
- Causa: `routes/admin.py:215-249` (só `opo` é verificado), `routes/patients.py:162`, `routes/rounds.py:109`.
- Correção: checar `edot_id` do setor contra o escopo do usuário e contra o `edot_id` do paciente/ronda.

**M6. Correção de ronda (`PUT /rounds/<id>`) sem validação e com resultados incoerentes**
- Aceita `turno` fora de `TURNOS` (200), `potenciais_encontrados` -5 ou "abc" e `leitos_visitados` -1 (200).
- `{"potenciais_encontrados":10}` numa ronda com novos=1/acomp=2 → 200 mas o total volta a 3 (descartado em silêncio).
- Ronda legada (só total=9) + `{"potenciais_novos":2}` → novos=2, acompanhamento=null, total=9 (incoerente).
- Permite "corrigir" ronda ainda aberta (docstring diz "ronda encerrada").
- Causa: `routes/rounds.py:182-210`. Correção: validar todos os campos, rejeitar total divergente, exigir `data_fim`.

**M7. Encerramento concorrente: as duas requisições têm sucesso (última sobrescreve)**
- Dois `POST /rounds/<id>/encerrar` simultâneos → `[200, 200]` em 5/5 tentativas; contagens finais dependem da ordem.
- Causa: `routes/rounds.py:147` (check-then-act sem lock). Correção: `SELECT ... FOR UPDATE`
  (`with_for_update()`) ou `UPDATE ... WHERE data_fim IS NULL` verificando rowcount.

**M8. Paciente arquivado não pode ser recadastrado nem desarquivado**
- Após arquivar, `POST /patients/` com mesmo nome+prontuário → 409 ("já cadastrado") e não existe endpoint de
  desarquivar (`/patients/<id>/desarquivar` → 404). Um arquivamento por engano bloqueia o caso para sempre.
- Causa: `routes/patients.py:135-136` (checa duplicidade incluindo arquivados) + ausência de rota.
- Correção: ignorar arquivados na checagem de duplicidade (a constraint `uq_nome_prontuario_edot` também precisa
  considerar isso) e/ou criar `POST /patients/<id>/desarquivar` restrito.

**M9. Login com credenciais erradas na UI não mostra mensagem (página só recarrega)**
- Tela `/`: e-mail/senha inválidos → a resposta 401 cai no tratamento global de `Api.req`, que limpa a sessão e faz
  `window.location.href='/'`; o alerta "Credenciais inválidas" nunca aparece (confirmado com Playwright).
- Causa: `frontend/js/api.js:36-40`. Correção: não redirecionar em 401 para `/auth/login` (ou passar flag para tratar
  o erro no `auth.js`).

**M10. CORS aberto para qualquer origem**
- `OPTIONS /patients/` com `Origin: https://evil.example` → `Access-Control-Allow-Origin: https://evil.example`
  (e `*` nas demais respostas). Confirmado também no staging.
- Causa: `app.py:175` (`CORS(app)` sem `origins`). Correção: restringir às origens do próprio front (ou remover CORS,
  já que o front é servido pela mesma origem).

**M11. Indicadores com janelas de período inconsistentes**
- `GET /stats/` sem filtros: pacientes/funil/entrevistas usam o período completo, mas rondas/leitos usam 30 dias
  (`periodo_dias: 30`). Reproduzido: paciente e ronda com 60 dias → `possiveis_doadores=1`, `rondas_no_periodo=0`;
  `GET /reports/dashboard.csv` sem filtros mostra `Rondas Realizadas;1`.
- `pacientes_por_status` ignora qualquer filtro de período (`?data_fim=2000-01-01` ainda retorna os status atuais).
- Causa: `routes/stats.py:79` e `:90-95`. Correção: aplicar o mesmo `desde/ate` a todos os blocos (ou rotular).

### BAIXO

- **B1. Default `potencial_doador` inválido (conhecido):** `POST /patients/` sem `status` → 400 "Status inválido:
  potencial_doador". `routes/patients.py:144`; `ronda.js` usa o mesmo fallback. Correção: default `sedacao_continua`
  (ou incluir o status em `STATUS_PACIENTE`/labels). A UI atual sempre envia um status, então o impacto é na API.
- **B2. Mensagem de erro de `/arquivar` desatualizada (conhecido):** cita "M.E. Sem Doação" e omite Acompanhamento
  Pausado, C.I.M., N.A.F., PCR. `routes/patients.py:245`. Gerar a mensagem a partir de `STATUS_ARQUIVAVEIS`.
- **B3. Datas inválidas viram `null` em silêncio:** `data_nascimento:"31/01/1970"` ou `19700101` → 201 com
  `data_nascimento:null`; PUT `data_internacao:123` apaga o valor. `routes/patients.py:49-64`,
  `routes/entrevistas.py:25-33`. Retornar 400.
- **B4. Valores fora de faixa aceitos:** `leitos_visitados:-5` no encerramento, `idade:-5` em entrevista,
  `geo_lat:999`, `data_nascimento` no futuro, `data_entrevista` anterior a `data_obito`, `nome:""` no PUT de paciente
  (200 com nome vazio).
- **B5. Validação fraca de usuários:** senha de 1 caractere aceita na criação (o `alterar-senha` exige 6), e-mail
  sem formato aceito, `edot_coord` sem `edot_id`/`opo` sem `opo_id` criados (usuários inutilizáveis),
  `nome:["lista"]` é gravado como `"{lista}"`, `edot_coord` consegue gravar `opo_id` de outra OPO no usuário criado.
  `routes/admin.py:42-86`.
- **B6. Admin pode desativar a si mesmo** (`POST /admin/usuarios/<próprio id>/desativar` → 200; risco de lockout).
- **B7. Entrevista incoerente via PUT:** `PUT /entrevistas/<id> {"resultado":"cim"}` (sem `cim_absoluta`) → 200 com
  `resultado=cim`, `cim_absoluta=false`, sem motivo — estado que o POST proíbe. `routes/entrevistas.py:200-205`.
- **B8. `edot_id` como string ("123") → 403 "Sem acesso"** em vez de 400/201 (`_check_edot_access` compara int×str).
  `routes/patients.py:26-34`.
- **B9. Cabeçalhos de segurança ausentes:** sem `X-Content-Type-Options`, `X-Frame-Options`/CSP `frame-ancestors`;
  no staging também sem `Strict-Transport-Security`. Local o header `Server: gunicorn` é exposto.

## 3. Suspeitas / pontos de regra de negócio (não classificados como bug)

- `opo` consegue **encerrar** ronda aberta (`POST /rounds/<id>/encerrar` → 200), embora não possa iniciá-la e a UI
  não ofereça escrita ao perfil OPO (`ronda.js:20`). Confirmar regra.
- Um mesmo usuário pode ter várias rondas abertas simultâneas na mesma EDOT.
- `cet_admin` recebe 403 ao criar paciente/entrevista/arquivar, mas a docstring de `criar_paciente`
  (`routes/patients.py:117`) diz "Apenas edot_coord, edot_membro e cet_admin"; a UI de ronda trata `cet_admin` como
  "pode escrever" mas bloqueia por falta de `edot_id`.
- "Em acompanhamento" sugerido no encerramento conta todos os pacientes não arquivados da EDOT, inclusive desfechos
  finais não arquivados (ex.: `me_com_doacao`) e casos registrados em outras rondas abertas.
- No primeiro boot com 2 workers e banco vazio, um worker registrou `create_all erro (ignorado): DuplicateTable`
  (corrida entre workers). Foi inofensivo (o outro worker criou tudo), mas depende do `try/except` genérico; no
  segundo boot não houve erro.

## 4. Verificação no staging real (https://raskolnikov-staging.up.railway.app)

Somente `pytest qa -m publico` (sem login, sem escrita, sem carga; 0 tentativas de login com credenciais):
**173 passaram, 4 falharam.**
- `/health` → 200 `{"commit":"abf1157","environment":"staging","status":"ok","version":"v2"}`.
- 9 páginas do frontend → 200, `text/html`, `Cache-Control: no-cache`; os 9 JS e os CSS referenciados → 200.
- 33 endpoints protegidos → 401 sem token; → 401/422 com tokens inválidos (`lixo`, `a.b.c`, `alg=none` com
  `perfil=cet_admin`).
- `/debug`, `/rodar-migracao`, `/rodar-seed` (GET/POST) → 401 sem token e com token inválido.
- `/criar-admin` GET/POST sem login → 401 (já existe admin).
- Path traversal em `/static/js|css` → 404; `/auth/login` com JSON malformado/vazio → 400; rota inexistente → 404.
- **Falhas (bugs M10/B9 confirmados no staging):** preflight com `Origin: https://evil.example` devolve
  `Access-Control-Allow-Origin: https://evil.example` (páginas: `*`); sem `X-Content-Type-Options`; sem
  `X-Frame-Options`/CSP; sem HSTS.

## 5. Como rodar

```bash
# API local
QA_BASE_URL=http://127.0.0.1:8099 QA_BOOTSTRAP=1 QA_JWT_SECRET=<JWT_SECRET_KEY local> pytest qa -q
# Staging (CI): QA_BASE_URL + QA_ADMIN_USER/QA_ADMIN_PASS de um cet_admin dedicado
pytest qa -v
# Só a parte pública
QA_BASE_URL=https://raskolnikov-staging.up.railway.app pytest qa -m publico
# UI
QA_BASE_URL=http://127.0.0.1:8099 QA_ADMIN_USER=... QA_ADMIN_PASS=... node qa/ui/ui_smoke.js
```
Detalhes de variáveis e dados criados em `qa/README.md`.
