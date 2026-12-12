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
- Se houver **colunas novas**, chamar `/rodar-migracao` logado como `cet_admin`
  (ver "Como chamar" abaixo) e conferir que a resposta lista as colunas
  (ex.: `cim_ok: true`).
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
5. Criar o primeiro admin (liberado só enquanto não existe nenhum `cet_admin`
   ativo no banco). Não há senha padrão: você escolhe. No console do navegador
   (F12), com o site do ambiente aberto:
   ```js
   fetch('/criar-admin', { method: 'POST', headers: { 'Content-Type': 'application/json' },
     body: JSON.stringify({ email: 'voce@exemplo', senha: 'SENHA-LONGA-AQUI', nome: 'Seu Nome' }) })
     .then(r => r.json()).then(console.log)
   ```
   Senha com 10+ caracteres. Faça isso logo após o deploy: até existir um admin,
   qualquer pessoa que acerte a URL poderia criá-lo.
6. Popular dados de teste: logar como `cet_admin` e chamar `/rodar-seed`.

## Variáveis obrigatórias em produção
`SECRET_KEY` e `JWT_SECRET_KEY` **precisam** estar definidas no Railway (produção
e staging, com valores diferentes entre si e entre ambientes). Com
`create_app('production')`, a aplicação **recusa subir** se alguma estiver
ausente, vazia ou igual ao valor padrão de `config.py` — esses padrões são
públicos (estão no código) e permitiriam forjar tokens de qualquer perfil.

Gerar um valor:
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Trocar `JWT_SECRET_KEY` invalida os tokens emitidos: todos precisam logar de novo.

O `railway.toml` define `healthcheckPath = "/health"`: um deploy que não sobe
(ex.: variável faltando) falha no healthcheck e a versão anterior continua no ar.

## Endpoints operacionais (restritos a `cet_admin`)
| Endpoint          | Acesso                                                        |
|-------------------|---------------------------------------------------------------|
| `/health`         | Público — status, ambiente e commit                           |
| `/rodar-migracao` | `cet_admin` — aplica colunas novas e retorna o estado (idempotente) |
| `/rodar-seed`     | `cet_admin` — popula dados de exemplo                         |
| `/debug`          | `cet_admin` — tipo de banco, total de usuários                |
| `/criar-admin`    | Só cria o **primeiro** `cet_admin` (POST com email/senha). Existindo um: sem login 401, outro perfil 403, admin 409 |

Sem token → `401`; logado sem perfil `cet_admin` → `403`.
Em **todas** as rotas autenticadas o token é conferido no banco a cada chamada:
usuário desativado, ou com perfil/EDOT/OPO alterados, recebe `401` e precisa
logar de novo, mesmo com o token ainda dentro das 8h.

### Como chamar
Abrir a URL direto no navegador **não funciona** (o navegador não envia o token).
Logado no sistema como `cet_admin`, abrir o console do navegador (F12) e rodar:

```js
fetch('/rodar-migracao', { headers: { Authorization: 'Bearer ' + localStorage.getItem('edot_token') } })
  .then(r => r.json()).then(console.log)
```

Troque `/rodar-migracao` pelo endpoint desejado. Via terminal: obter o token em
`POST /auth/login` e enviar `Authorization: Bearer <token>`.

⚠️ Versões antigas do `/criar-admin` e do seed criavam `admin@cet.gov.br` com a
senha fixa `senha123` (pública no código). Em qualquer ambiente onde esse usuário
exista, troque a senha ou desative-o.

## Melhoria futura (fora do escopo atual)
Substituir a migração caseira (`_migrar_colunas` em `app.py`) por **migrações
Alembic/Flask‑Migrate** versionadas. O staging já reduz muito o risco; a migração
versionada o elimina.
