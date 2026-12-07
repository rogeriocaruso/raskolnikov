# Deploy & Ambientes — Buscativa‑RS

Guia de como publicar mudanças com segurança, usando **staging** (ambiente de
testes) antes de produção. Nasceu de incidentes em que mudanças testadas só em
SQLite local quebraram no PostgreSQL de produção.

## Ambientes

| Ambiente   | Branch     | Banco                         | Uso                          |
|------------|------------|-------------------------------|------------------------------|
| Produção   | `main`     | Postgres de produção          | Usuários reais               |
| Staging    | `develop`  | Postgres **separado** (staging)| Testes antes de liberar      |
| Local      | —          | SQLite (`raskolnikov.db`)     | Desenvolvimento rápido       |

> Confirme no Railway qual branch a **produção** usa hoje
> (serviço → Settings → Source) e ajuste se necessário.

Ambos (produção e staging) rodam com `FLASK_ENV=production` — mesma
`ProductionConfig` (que lê `DATABASE_URL` e fixa o driver `psycopg2`). A única
diferença é o **banco**: cada ambiente aponta para o seu próprio Postgres.

## Fluxo de publicação

```
feature  →  develop  →  (deploy automático no STAGING)  →  testar  →  merge em main  →  (deploy em PRODUÇÃO)
```

1. Desenvolva e commite em `develop` (ou faça merge da sua branch de trabalho nele).
2. O push em `develop` dispara o deploy no **staging**.
3. **Teste no staging** (ver checklist abaixo).
4. Só então `merge develop → main` para liberar em produção.

## Regra de ouro — mudanças de schema (colunas/tabelas)
Toda mudança que altera o banco **tem que ser testada no staging (Postgres)**
antes do merge — é onde bugs de migração aparecem (o SQLite local não pega).

Checklist de teste no staging após o deploy:
- Abrir `GET /health` → conferir `environment` = `staging` e o `commit` esperado.
- Se houver **colunas novas**, abrir `GET /rodar-migracao` e conferir que a
  resposta lista as colunas (ex.: `cim_ok: true`).
- Exercitar as telas afetadas (dashboard, pacientes, rondas, tecidos).
- Confirmar que a **faixa "AMBIENTE DE TESTES"** aparece no topo (indicando staging).

## Setup do staging no Railway (uma vez)
1. Criar o branch `develop` a partir do branch de produção.
2. Railway → seletor de *environment* (topo) → **New Environment** `staging`
   (pode “forkar” o de produção para herdar a config dos serviços).
3. Garantir um **Postgres separado** no staging (NÃO reutilizar o de produção).
4. Serviço do app em staging:
   - **Source → branch `develop`**.
   - Variáveis: `FLASK_ENV=production`;
     `DATABASE_URL = ${{Postgres.DATABASE_URL}}` (o Postgres **do** staging);
     `JWT_SECRET_KEY` e `SECRET_KEY` próprios (diferentes de produção).
5. Popular dados de teste: `GET /rodar-seed` e `GET /criar-admin`.

## Endpoints operacionais (usar com cuidado)
- `GET /health` — status, ambiente e commit.
- `GET /rodar-migracao` — aplica colunas novas e retorna o estado (idempotente).
- `GET /rodar-seed` — popula dados de exemplo.
- `GET /criar-admin` — cria o admin padrão.

⚠️ **Segurança:** hoje esses endpoints são **abertos**. Depois de estabilizar,
proteja (exigir login de `cet_admin`) ou remova de produção. São aceitáveis em
staging, mas em produção representam risco.

## Melhoria futura (fora do escopo atual)
Substituir a migração caseira (`_migrar_colunas` em `app.py`) por **migrações
Alembic/Flask‑Migrate** versionadas. O staging já reduz muito o risco; a migração
versionada o elimina.
