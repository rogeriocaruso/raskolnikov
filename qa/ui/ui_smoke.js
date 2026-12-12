/**
 * Testes de UI com Playwright (Node). Fora da coleta do pytest.
 *
 *   QA_BASE_URL=http://127.0.0.1:8099 QA_ADMIN_USER=... QA_ADMIN_PASS=... node qa/ui/ui_smoke.js
 *
 * Usa o cet_admin para criar/reutilizar a EDOT "QA-A1" (1ª OPO) e usuários
 * qa-ui-<perfil>@qa.test (senha redefinida a cada execução). Todos os dados
 * criados têm prefixo "QA-". Sai com código 1 se algum cenário falhar.
 */
const { chromium } = require('playwright');
const crypto = require('crypto');

const BASE = (process.env.QA_BASE_URL || 'http://127.0.0.1:8099').replace(/\/$/, '');
const ADMIN_USER = process.env.QA_ADMIN_USER || 'admin@cet.gov.br';
const ADMIN_PASS = process.env.QA_ADMIN_PASS || 'senha123';
const PAGINAS = ['/dashboard', '/ronda', '/paciente', '/entrevista', '/stats', '/admin', '/tutorial', '/treinamento'];
const uid = () => crypto.randomBytes(4).toString('hex');

const resultados = [];
function registrar(nome, ok, detalhe = '') {
  resultados.push({ nome, ok, detalhe });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${nome}${detalhe ? '  — ' + detalhe : ''}`);
}

async function api(metodo, caminho, corpo, token) {
  const h = { 'Content-Type': 'application/json' };
  if (token) h.Authorization = `Bearer ${token}`;
  const r = await fetch(BASE + caminho, { method: metodo, headers: h, body: corpo ? JSON.stringify(corpo) : undefined });
  let d = {};
  try { d = await r.json(); } catch (e) {}
  return { status: r.status, d };
}

async function login(email, senha) {
  const r = await api('POST', '/auth/login', { email, senha });
  if (r.status !== 200) throw new Error(`login ${email}: ${r.status}`);
  return r.d.access_token;
}

// O servidor permite uma ronda aberta por usuário e EDOT: encerra as que o
// usuário do token deixou abertas (execuções anteriores) antes de abrir outra.
async function fecharRondasAbertas(token) {
  const uidToken = JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString()).user_id;
  for (let pagina = 1; pagina <= 10; pagina++) {
    const d = (await api('GET', `/rounds/?per_page=100&page=${pagina}`, null, token)).d;
    for (const r of d.rondas || []) {
      if (r.usuario_id === uidToken && !r.data_fim) await api('POST', `/rounds/${r.id}/encerrar`, {}, token);
    }
    if (pagina >= (d.pages || 0)) break;
  }
}

async function preparar() {
  const adm = await login(ADMIN_USER, ADMIN_PASS);
  const opos = (await api('GET', '/admin/opos', null, adm)).d.opos.sort((a, b) => a.id - b.id);
  if (!opos.length) throw new Error('Nenhuma OPO — rode o seed');
  const opo = opos[0];
  let edot = (await api('GET', '/admin/edots', null, adm)).d.edots.find(e => e.nome === 'QA-A1' && e.opo_id === opo.id);
  if (!edot) edot = (await api('POST', '/admin/edots', { nome: 'QA-A1', sigla: 'QA-A1', hospital_nome: 'Hospital QA-A1', opo_id: opo.id }, adm)).d.edot;
  const usuarios = (await api('GET', '/admin/usuarios', null, adm)).d.usuarios;
  const creds = { admin: { email: ADMIN_USER, senha: ADMIN_PASS } };
  for (const [perfil, vinc] of [['opo', { opo_id: opo.id }], ['edot_coord', { edot_id: edot.id }], ['edot_membro', { edot_id: edot.id }]]) {
    const email = `qa-ui-${perfil}@qa.test`;
    const senha = 'QA-' + uid() + uid();
    const ex = usuarios.find(u => u.email === email);
    if (ex) await api('PUT', `/admin/usuarios/${ex.id}`, { senha, ativo: true, perfil, edot_id: vinc.edot_id || null, opo_id: vinc.opo_id || null }, adm);
    else await api('POST', '/admin/usuarios', { nome: `QA-UI ${perfil}`, email, senha, perfil, ...vinc }, adm);
    creds[perfil] = { email, senha };
  }
  return { adm, edot, creds };
}

function vigiar(page, erros) {
  // 'Failed to load resource' (4xx esperados por perfil) é ignorado aqui; 5xx são capturados abaixo.
  page.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) erros.push('console: ' + m.text()); });
  page.on('pageerror', e => erros.push('pageerror: ' + e.message));
  page.on('response', r => { if (r.status() >= 500) erros.push(`HTTP ${r.status()} ${r.url()}`); });
}

async function loginUI(browser, { email, senha }) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const erros = [];
  vigiar(page, erros);
  await page.goto(BASE + '/');
  await page.fill('#email', email);
  await page.fill('#senha', senha);
  await Promise.all([page.waitForURL('**/dashboard', { timeout: 15000 }), page.click('#form-login button[type=submit]')]);
  return { ctx, page, erros };
}

async function cenarioLoginInvalido(browser) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.goto(BASE + '/');
  await page.fill('#email', `qa-naoexiste-${uid()}@qa.test`);
  await page.fill('#senha', 'errada');
  await page.click('#form-login button[type=submit]');
  // Esperado: mensagem "Credenciais inválidas" visível na tela de login.
  const txt = await page.waitForSelector('#alerta-login.visivel', { timeout: 5000 })
    .then(() => page.textContent('#alerta-login')).catch(() => '(nenhuma mensagem exibida; a página recarregou)');
  registrar('login inválido mostra "Credenciais inválidas"', /Credenciais inválidas/.test(txt), txt);
  await ctx.close();
}

async function cenarioNavegacao(browser, perfil, cred) {
  const { ctx, page, erros } = await loginUI(browser, cred);
  for (const p of PAGINAS) {
    await page.goto(BASE + p);
    await page.waitForLoadState('networkidle');
  }
  registrar(`navegação ${perfil}: sem erros de console/500`, erros.length === 0, erros.slice(0, 5).join(' | '));
  // Logout: limpar sessão e acessar página protegida → volta ao login
  await page.evaluate(() => localStorage.clear());
  await page.goto(BASE + '/ronda');
  await page.waitForURL(u => new URL(u).pathname === '/', { timeout: 10000 }).catch(() => {});
  registrar(`sem sessão ${perfil}: /ronda redireciona ao login`, new URL(page.url()).pathname === '/', page.url());
  await ctx.close();
}

async function cenarioFluxoRonda(browser, cred) {
  await fecharRondasAbertas(await login(cred.email, cred.senha));
  const { ctx, page, erros } = await loginUI(browser, cred);
  page.on('dialog', d => d.dismiss());
  await page.goto(BASE + '/ronda');
  await page.click('#btn-nova-ronda');
  await page.selectOption('#r-turno', 'manha');
  await page.fill('#r-obs', 'QA-UI ronda');
  await page.click('#btn-iniciar');
  await page.waitForSelector('#btn-novo-paciente-ronda', { state: 'visible', timeout: 20000 });
  registrar('UI: iniciar ronda abre o detalhe', true);

  const nome = 'QA-' + uid().slice(0, 4).toUpperCase();
  await page.click('#btn-novo-paciente-ronda');
  await page.fill('#rp-nome', nome);
  await page.fill('#rp-prontuario', 'QA-UI' + uid());
  await page.selectOption('#rp-status', 'sedacao_continua');
  await page.click('#btn-salvar-paciente');
  const linha = page.locator('#tbody-pacientes-ronda tr', { hasText: nome });
  await linha.waitFor({ timeout: 10000 }).then(() => registrar('UI: paciente cadastrado na ronda', true))
    .catch(async () => registrar('UI: paciente cadastrado na ronda', false, await page.textContent('#alerta-paciente')));

  await linha.getByRole('button', { name: 'Pausar Sedação' }).click();
  await page.click('#btn-confirmar-status');
  await page.locator('#tbody-pacientes-ronda tr', { hasText: nome }).getByText('Sedação Pausada').waitFor({ timeout: 10000 })
    .then(() => registrar('UI: transição de status pelo botão', true))
    .catch(() => registrar('UI: transição de status pelo botão', false));

  await page.click('#btn-encerrar-detalhe');
  await page.waitForSelector('#modal-encerrar', { state: 'visible' });
  await page.waitForTimeout(500);
  const novos = await page.inputValue('#e-pot-novos');
  registrar('UI: encerramento pré-preenche novos=1', novos === '1', `novos=${novos}`);
  await page.fill('#e-leitos', '8');
  await page.click('#btn-encerrar');
  await page.waitForSelector('#btn-encerrar-detalhe', { state: 'hidden', timeout: 15000 })
    .then(() => registrar('UI: ronda encerrada', true))
    .catch(() => registrar('UI: ronda encerrada', false));
  registrar('UI fluxo ronda: sem erros de console/500', erros.length === 0, erros.slice(0, 5).join(' | '));
  await ctx.close();
}

async function cenarioXSS(browser, cred, adm, edot) {
  const tok = await login(cred.email, cred.senha);
  await fecharRondasAbertas(tok);
  // 1) nome de paciente com aspas simples dentro do onclick do botão de status (ronda.js)
  const ronda = (await api('POST', '/rounds/', { edot_id: edot.id, turno: 'manha', observacoes: 'QA-xss' }, tok)).d.ronda;
  const nomeXss = "QA');window.__xss1=1;('";
  await api('POST', '/patients/', { nome: nomeXss, prontuario: 'QA-X' + uid(), edot_id: edot.id, status: 'sedacao_continua', ronda_id: ronda.id }, tok);
  // 2) diagnóstico de entrevista renderizado com innerHTML sem escape (entrevista.js)
  await api('POST', '/entrevistas/', { iniciais: 'QA', prontuario: 'QA-X' + uid(), edot_id: edot.id, resultado: 'naf', diagnostico: '<img src=x onerror="window.__xss2=1">' }, tok);
  // 3) turno de ronda (PUT de correção não valida) renderizado sem escape (labelTurno)
  // (ronda aberta pelo admin: o usuário já tem a ronda 1 aberta nesta EDOT)
  await fecharRondasAbertas(adm);
  const r2 = (await api('POST', '/rounds/', { edot_id: edot.id, turno: 'tarde', observacoes: 'QA-xss' }, adm)).d.ronda;
  await api('POST', `/rounds/${r2.id}/encerrar`, {}, adm);
  const put = await api('PUT', `/rounds/${r2.id}`, { turno: '<style onload=Q=1>' }  /* coluna tem 20 chars */, adm);

  const { ctx, page } = await loginUI(browser, cred);
  page.on('dialog', d => d.dismiss());
  await page.goto(BASE + '/ronda');
  await page.waitForLoadState('networkidle');
  const xss3 = await page.evaluate(() => window.Q === 1);
  registrar('XSS armazenado via turno da ronda (lista de rondas) NÃO executa', !xss3, `PUT turno HTTP ${put.status}`);
  await page.evaluate(id => window.abrirDetalhe(id), ronda.id);
  await page.waitForTimeout(1000);
  const btn = page.locator('#tbody-pacientes-ronda tr', { hasText: "QA');" }).first().getByRole('button', { name: 'Pausar Sedação' });
  await btn.click().catch(() => {});
  const xss1 = await page.evaluate(() => window.__xss1 === 1);
  registrar('XSS via nome do paciente no onclick (detalhe da ronda) NÃO executa', !xss1);
  await page.keyboard.press('Escape');
  await page.goto(BASE + '/entrevista');
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(500);
  const xss2 = await page.evaluate(() => window.__xss2 === 1);
  registrar('XSS armazenado via diagnóstico (lista de entrevistas) NÃO executa', !xss2);
  await page.goto(BASE + '/dashboard');
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(500);
  const xss3b = await page.evaluate(() => window.Q === 1);
  registrar('XSS armazenado via turno da ronda (dashboard) NÃO executa', !xss3b);
  await ctx.close();
}

(async () => {
  const { adm, edot, creds } = await preparar();
  const browser = await chromium.launch();
  try {
    await cenarioLoginInvalido(browser);
    for (const perfil of ['admin', 'opo', 'edot_coord', 'edot_membro']) {
      await cenarioNavegacao(browser, perfil, creds[perfil]).catch(e => registrar(`navegação ${perfil}`, false, e.message));
    }
    await cenarioFluxoRonda(browser, creds.edot_membro).catch(e => registrar('fluxo ronda', false, e.message));
    await cenarioXSS(browser, creds.edot_coord, adm, edot).catch(e => registrar('XSS', false, e.message));
  } finally {
    await browser.close();
  }
  const falhas = resultados.filter(r => !r.ok).length;
  console.log(`\n${resultados.length - falhas} passaram, ${falhas} falharam`);
  process.exit(falhas ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
