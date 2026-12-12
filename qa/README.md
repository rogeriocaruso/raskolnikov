# Suíte de QA (black-box, via HTTP)

Testes que exercitam a aplicação **rodando** (local ou staging) por HTTP. Dependências:
apenas `pytest` e `requests` (`pip install pytest requests`). A UI (Playwright/Node) fica em
`qa/ui/`, fora da coleta do pytest.

Sem `QA_BASE_URL` definida, **nada em `qa/` é coletado** (`qa/conftest.py` define
`collect_ignore_glob`): o `pytest` da raiz/CI continua rodando só `tests/`.

Testes que expõem bugs **falham de propósito** (sem skip/xfail); o nome/docstring descreve o
comportamento esperado. Ver `qa/RELATORIO.md`.

## Variáveis de ambiente

| Variável | Uso |
|---|---|
| `QA_BASE_URL` | URL do servidor (obrigatória para coletar a suíte) |
| `QA_ADMIN_USER` / `QA_ADMIN_PASS` | um `cet_admin` (defaults `qa-admin@local` / `senha-local-qa-123`, criados pelo bootstrap só em ambiente local recém-criado) |
| `QA_BOOTSTRAP=1` | **só ambiente local descartável**: chama `/criar-admin` e `/rodar-seed` se faltar admin/OPOs e habilita testes que rodam o seed / `/criar-admin` |
| `QA_JWT_SECRET` | opcional, **só local**: `JWT_SECRET_KEY` do servidor, habilita o teste de token expirado |
| `QA_TIMEOUT` | timeout por requisição (s), default 30 |

Testes que dependem de `QA_BOOTSTRAP`/`QA_JWT_SECRET` são pulados com motivo explícito quando
a variável falta (falta de configuração, não bug escondido).

## Como rodar

```bash
# Local (ex.: servidor em 127.0.0.1:8099, banco descartável)
QA_BASE_URL=http://127.0.0.1:8099 QA_BOOTSTRAP=1 QA_JWT_SECRET=<JWT_SECRET_KEY local> pytest qa -q

# Staging com credenciais de um cet_admin dedicado (CI: .github/workflows/qa-staging.yml)
QA_BASE_URL=https://raskolnikov-staging.up.railway.app QA_ADMIN_USER=... QA_ADMIN_PASS=... pytest qa -v

# Somente testes sem autenticação (não fazem login, não escrevem dados)
QA_BASE_URL=https://raskolnikov-staging.up.railway.app pytest qa -m publico

# UI (Playwright de Node; não rode `playwright install` se o browser já existir)
QA_BASE_URL=http://127.0.0.1:8099 QA_ADMIN_USER=... QA_ADMIN_PASS=... node qa/ui/ui_smoke.js
```

## Dados criados

- Pré-requisito: **≥ 2 OPOs** no ambiente (só o seed cria OPOs). Se faltarem, a fixture
  `mundo` falha com a instrução: rodar `POST /rodar-seed` com um `cet_admin` (ou
  `QA_BOOTSTRAP=1` localmente).
- Reutilizados entre execuções (idempotente): EDOTs `QA-A1`, `QA-A2` (1ª OPO) e `QA-B1`
  (2ª OPO), setores `QA-UTI`, usuários `qa-<papel>@qa.test` e `qa-ui-<perfil>@qa.test`
  (a senha é redefinida aleatoriamente a cada execução).
- Criados a cada execução, sempre com prefixo `QA-`/`qa-tmp-`: pacientes, rondas,
  entrevistas, usuários temporários e EDOTs `QA-TMP-*` (para contagens exatas; não há endpoint
  para apagar EDOTs/pacientes, então eles acumulam — filtre por prefixo `QA-` para limpar).
  Usuários "vítima" de `test_admin.py` (inclusive `cet_admin`) são desativados ao fim do módulo.
- A suíte nunca altera dados que não criou. Exceções controladas: `/rodar-seed` e
  `POST /criar-admin` autenticado só rodam com `QA_BOOTSTRAP=1`; um teste tenta **uma vez** o
  login `admin@cet.gov.br`/`senha123` para detectar a credencial padrão.
- Os testes de concorrência (`test_duplicidade_concorrente_sem_500`,
  `test_encerrar_concorrente_apenas_um_sucesso`) disparam até 6 requisições paralelas.

## Arquivos

- `conftest.py` — cliente HTTP, login, fixture `mundo` (OPO A/B, EDOTs, usuários por perfil), fábricas.
- `test_publico.py` (`-m publico`) — health, páginas/estáticos, 401 sem token/token inválido,
  operacionais exigindo login, `/criar-admin` recusando, cabeçalhos de segurança/CORS.
- `test_auth.py`, `test_permissoes.py`, `test_admin.py`, `test_pacientes.py`, `test_rondas.py`,
  `test_entrevistas.py`, `test_stats_relatorios.py`, `test_operacionais.py`.
- `ui/ui_smoke.js` — login de cada perfil, navegação, fluxo de ronda/paciente pela UI, XSS armazenado.
