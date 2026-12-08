"""
Fixtures da suíte de QA (black-box, via HTTP).

Variáveis de ambiente:
  QA_BASE_URL        URL do servidor (default http://127.0.0.1:8099)
  QA_ADMIN_USER      email de um cet_admin (default admin@cet.gov.br)
  QA_ADMIN_PASS      senha desse cet_admin (default senha123 — só faz sentido local)
  QA_BOOTSTRAP       "1" para chamar /criar-admin e /rodar-seed se necessário (local)
  QA_JWT_SECRET      (opcional) JWT_SECRET_KEY do servidor; habilita testes de
                     token expirado/forjado. Nunca use o segredo de produção.

A suíte cria o próprio "mundo" de dados (EDOTs, setores e usuários com sufixo
único por execução) dentro de 2 OPOs existentes; não depende de dados prévios.
OPOs só podem ser criadas pelo seed — se houver menos de 2, rode com
QA_BOOTSTRAP=1 (local) ou rode o seed no ambiente.
"""
import os
import secrets
import uuid

import pytest
import requests

# Sem QA_BASE_URL definida, nada em qa/ é coletado: assim `pytest` na raiz
# (CI) continua rodando só tests/. Para rodar: QA_BASE_URL=... pytest qa
if not os.environ.get('QA_BASE_URL'):
    collect_ignore_glob = ['*.py']

BASE_URL = os.environ.get('QA_BASE_URL', 'http://127.0.0.1:8099').rstrip('/')
ADMIN_USER = os.environ.get('QA_ADMIN_USER', 'admin@cet.gov.br')
ADMIN_PASS = os.environ.get('QA_ADMIN_PASS', 'senha123')
BOOTSTRAP = os.environ.get('QA_BOOTSTRAP') == '1'
TIMEOUT = float(os.environ.get('QA_TIMEOUT', '30'))


class Api:
    """Cliente HTTP fino; `token=None` → sem Authorization."""

    def __init__(self, token=None, usuario=None, senha=None):
        self.token = token
        self.usuario = usuario or {}
        self.senha = senha
        self.s = requests.Session()

    def headers(self, extra=None):
        h = {}
        if self.token:
            h['Authorization'] = f'Bearer {self.token}'
        if extra:
            h.update(extra)
        return h

    def req(self, metodo, caminho, json=None, data=None, headers=None, **kw):
        return self.s.request(
            metodo, BASE_URL + caminho, json=json, data=data,
            headers=self.headers(headers), timeout=TIMEOUT, **kw)

    def get(self, caminho, **kw):
        return self.req('GET', caminho, **kw)

    def post(self, caminho, json=None, **kw):
        return self.req('POST', caminho, json=json, **kw)

    def put(self, caminho, json=None, **kw):
        return self.req('PUT', caminho, json=json, **kw)

    @property
    def id(self):
        return self.usuario.get('id')

    @property
    def edot_id(self):
        return self.usuario.get('edot_id')


def login(email, senha):
    r = requests.post(BASE_URL + '/auth/login', json={'email': email, 'senha': senha},
                      timeout=TIMEOUT)
    assert r.status_code == 200, f'login {email} falhou: {r.status_code} {r.text[:200]}'
    d = r.json()
    return Api(d['access_token'], d['usuario'], senha)


def pytest_configure(config):
    config.addinivalue_line(
        'markers', 'publico: só requisições sem autenticação válida, sem login, sem '
        'escrita — seguro para rodar contra o staging real (pytest qa -m publico)')


def uid():
    return uuid.uuid4().hex[:8]


@pytest.fixture(scope='session')
def base_url():
    try:
        r = requests.get(BASE_URL + '/health', timeout=TIMEOUT)
    except requests.RequestException as e:
        pytest.exit(f'Servidor inacessível em {BASE_URL}: {e}', returncode=3)
    assert r.status_code == 200
    return BASE_URL


@pytest.fixture(scope='session')
def anon(base_url):
    return Api()


@pytest.fixture(scope='session')
def admin(base_url):
    if BOOTSTRAP:
        requests.post(BASE_URL + '/criar-admin', timeout=TIMEOUT)
    a = login(ADMIN_USER, ADMIN_PASS)
    if BOOTSTRAP:
        if len(a.get('/admin/opos').json().get('opos', [])) < 2:
            a.post('/rodar-seed')
    return a


class Mundo:
    """Dados de teste: OPO A (EDOTs A1, A2) e OPO B (EDOT B1)."""


@pytest.fixture(scope='session')
def mundo(admin):
    opos = admin.get('/admin/opos').json()['opos']
    assert len(opos) >= 2, 'São necessárias >= 2 OPOs (rode o seed: QA_BOOTSTRAP=1)'
    m = Mundo()
    m.run = uid()
    m.opo_a, m.opo_b = opos[0], opos[1]

    def edot(opo, nome):
        r = admin.post('/admin/edots', json={
            'nome': f'QA {nome} {m.run}', 'sigla': f'Q{nome}{m.run[:4]}',
            'hospital_nome': f'Hospital QA {nome} {m.run}', 'opo_id': opo['id']})
        assert r.status_code == 201, r.text
        return r.json()['edot']

    m.edot_a1 = edot(m.opo_a, 'A1')
    m.edot_a2 = edot(m.opo_a, 'A2')
    m.edot_b1 = edot(m.opo_b, 'B1')

    def setor(e, nome):
        r = admin.post('/admin/setores', json={'nome': f'UTI {nome} {m.run}', 'edot_id': e['id']})
        assert r.status_code == 201, r.text
        return r.json()['setor']

    m.setor_a1 = setor(m.edot_a1, 'A1')
    m.setor_b1 = setor(m.edot_b1, 'B1')

    m.senhas = {}

    def user(chave, perfil, **extra):
        email = f'qa.{chave}.{m.run}@qa.test'
        senha = secrets.token_urlsafe(12)
        r = admin.post('/admin/usuarios', json=dict(
            nome=f'QA {chave}', email=email, senha=senha, perfil=perfil, **extra))
        assert r.status_code == 201, r.text
        m.senhas[chave] = (email, senha)
        return login(email, senha)

    m.opo_user_a = user('opoa', 'opo', opo_id=m.opo_a['id'])
    m.opo_user_b = user('opob', 'opo', opo_id=m.opo_b['id'])
    m.coord_a1 = user('coorda1', 'edot_coord', edot_id=m.edot_a1['id'])
    m.membro_a1 = user('membroa1', 'edot_membro', edot_id=m.edot_a1['id'])
    m.coord_a2 = user('coorda2', 'edot_coord', edot_id=m.edot_a2['id'])
    m.coord_b1 = user('coordb1', 'edot_coord', edot_id=m.edot_b1['id'])
    m.membro_b1 = user('membrob1', 'edot_membro', edot_id=m.edot_b1['id'])
    m.admin = admin
    return m


# ── Fábricas de dados ────────────────────────────────────────────────────────

def novo_paciente(cli, edot_id, status='sedacao_continua', esperado=201, **extra):
    corpo = dict(nome=f'Q{uid()[:4]}'.upper(), prontuario=f'P{uid()}', edot_id=edot_id,
                 status=status)
    corpo.update(extra)
    r = cli.post('/patients/', json=corpo)
    assert r.status_code == esperado, r.text
    return r.json().get('paciente') if r.status_code == 201 else r


def nova_ronda(cli, edot_id=None, **extra):
    corpo = dict(turno='plantao')
    if edot_id is not None:
        corpo['edot_id'] = edot_id
    corpo.update(extra)
    r = cli.post('/rounds/', json=corpo)
    assert r.status_code == 201, r.text
    return r.json()['ronda']


def nova_entrevista(cli, edot_id, **extra):
    corpo = dict(iniciais='ABC', prontuario=f'E{uid()}', edot_id=edot_id,
                 resultado='autorizacao', idade=50)
    corpo.update(extra)
    r = cli.post('/entrevistas/', json=corpo)
    assert r.status_code == 201, r.text
    return r.json()['entrevista']


@pytest.fixture
def fresh_user(mundo):
    """Cria um usuário descartável (edot_membro da A1) para testes destrutivos."""
    def _f(perfil='edot_membro', **extra):
        email = f'qa.tmp.{uid()}@qa.test'
        senha = secrets.token_urlsafe(12)
        corpo = dict(nome='QA tmp', email=email, senha=senha, perfil=perfil)
        if perfil in ('edot_membro', 'edot_coord'):
            corpo['edot_id'] = mundo.edot_a1['id']
        corpo.update(extra)
        r = mundo.admin.post('/admin/usuarios', json=corpo)
        assert r.status_code == 201, r.text
        return login(email, senha)
    return _f
