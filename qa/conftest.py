"""
Fixtures da suíte de QA (black-box, via HTTP). Dependências: pytest + requests.

Variáveis de ambiente:
  QA_BASE_URL     URL do servidor. SEM ela, nada em qa/ é coletado (o `pytest`
                  da raiz/CI continua rodando só tests/).
  QA_ADMIN_USER   email de um cet_admin (default qa-admin@local — só local)
  QA_ADMIN_PASS   senha desse cet_admin (default senha-local-qa-123 — só local)
  QA_BOOTSTRAP    "1" = ambiente local descartável: chama /criar-admin e
                  /rodar-seed se faltar admin/OPOs, e habilita testes que rodam o seed.
  QA_JWT_SECRET   (opcional) JWT_SECRET_KEY do servidor local; habilita o teste
                  de token expirado. Nunca use o segredo de staging/produção.

Dados: a suíte usa as 2 primeiras OPOs existentes e cria/reutiliza EDOTs
"QA-A1", "QA-A2" (OPO A) e "QA-B1" (OPO B), setores "QA-UTI" e usuários
qa-<papel>@qa.test (senha redefinida a cada execução). Registros por teste
(pacientes, rondas, entrevistas, usuários e EDOTs temporários) têm prefixo
"QA-". A suíte nunca altera nem apaga dados que não criou.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid

import pytest
import requests

if not os.environ.get('QA_BASE_URL'):
    collect_ignore_glob = ['*.py']

BASE_URL = os.environ.get('QA_BASE_URL', 'http://127.0.0.1:8099').rstrip('/')
ADMIN_USER = os.environ.get('QA_ADMIN_USER', 'qa-admin@local')
ADMIN_PASS = os.environ.get('QA_ADMIN_PASS', 'senha-local-qa-123')
BOOTSTRAP = os.environ.get('QA_BOOTSTRAP') == '1'
JWT_SECRET = os.environ.get('QA_JWT_SECRET')
TIMEOUT = float(os.environ.get('QA_TIMEOUT', '30'))

requer_bootstrap = pytest.mark.skipif(
    not BOOTSTRAP, reason='requer QA_BOOTSTRAP=1 (ambiente local descartável): roda /rodar-seed')
requer_jwt_secret = pytest.mark.skipif(
    not JWT_SECRET, reason='requer QA_JWT_SECRET (segredo JWT do servidor LOCAL)')


def pytest_configure(config):
    config.addinivalue_line(
        'markers', 'publico: só requisições sem autenticação válida, sem login, sem '
        'escrita — seguro para o staging real (pytest qa -m publico)')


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
        return self.s.request(metodo, BASE_URL + caminho, json=json, data=data,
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


def uid():
    return uuid.uuid4().hex[:8]


def jwt_hs256(claims, secret):
    """Assina um JWT HS256 sem depender de PyJWT."""
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
    h = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())
    p = b64(json.dumps(claims).encode())
    s = b64(hmac.new(secret.encode(), f'{h}.{p}'.encode(), hashlib.sha256).digest())
    return f'{h}.{p}.{s}'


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
        # Bootstrap do primeiro admin (só funciona em banco sem cet_admin ativo).
        requests.post(BASE_URL + '/criar-admin', timeout=TIMEOUT,
                      json={'email': ADMIN_USER, 'senha': ADMIN_PASS})
    a = login(ADMIN_USER, ADMIN_PASS)
    if BOOTSTRAP and len(a.get('/admin/opos').json().get('opos', [])) < 2:
        a.post('/rodar-seed')
    return a


class Mundo:
    """Dados de teste: OPO A (EDOTs QA-A1, QA-A2) e OPO B (EDOT QA-B1)."""


def _garantir_edot(admin, opo, nome):
    for e in admin.get('/admin/edots').json()['edots']:
        if e['nome'] == nome and e['opo_id'] == opo['id']:
            return e
    r = admin.post('/admin/edots', json={'nome': nome, 'sigla': nome,
                                         'hospital_nome': f'Hospital {nome}', 'opo_id': opo['id']})
    assert r.status_code == 201, r.text
    return r.json()['edot']


def _garantir_setor(admin, edot, nome='QA-UTI'):
    for s in admin.get(f'/admin/setores?edot_id={edot["id"]}').json()['setores']:
        if s['nome'] == nome:
            return s
    r = admin.post('/admin/setores', json={'nome': nome, 'edot_id': edot['id']})
    assert r.status_code == 201, r.text
    return r.json()['setor']


def _garantir_usuario(admin, email, perfil, **vinc):
    """Cria o usuário ou, se já existe (execução anterior), redefine senha/vínculos."""
    senha = 'QA-' + secrets.token_urlsafe(12)
    corpo = dict(nome=f'QA-{email.split("@")[0]}', email=email, senha=senha, perfil=perfil, **vinc)
    r = admin.post('/admin/usuarios', json=corpo)
    if r.status_code == 409:
        u = [x for x in admin.get('/admin/usuarios').json()['usuarios'] if x['email'] == email][0]
        r = admin.put(f'/admin/usuarios/{u["id"]}', json=dict(
            senha=senha, ativo=True, perfil=perfil, edot_id=vinc.get('edot_id'), opo_id=vinc.get('opo_id')))
        assert r.status_code == 200, r.text
    else:
        assert r.status_code == 201, r.text
    return login(email, senha), senha


@pytest.fixture(scope='session')
def mundo(admin):
    opos = sorted(admin.get('/admin/opos').json()['opos'], key=lambda o: o['id'])
    if len(opos) < 2:
        pytest.fail(f'O ambiente {BASE_URL} tem {len(opos)} OPO(s); a suíte precisa de >= 2. '
                    'OPOs só são criadas pelo seed: rode POST /rodar-seed com um cet_admin '
                    '(ou QA_BOOTSTRAP=1 em ambiente local).', pytrace=False)
    m = Mundo()
    m.admin = admin
    m.opo_a, m.opo_b = opos[0], opos[1]
    m.edot_a1 = _garantir_edot(admin, m.opo_a, 'QA-A1')
    m.edot_a2 = _garantir_edot(admin, m.opo_a, 'QA-A2')
    m.edot_b1 = _garantir_edot(admin, m.opo_b, 'QA-B1')
    m.setor_a1 = _garantir_setor(admin, m.edot_a1)
    m.setor_b1 = _garantir_setor(admin, m.edot_b1)
    m.senhas = {}

    def user(chave, perfil, **vinc):
        email = f'qa-{chave}@qa.test'
        cli, senha = _garantir_usuario(admin, email, perfil, **vinc)
        m.senhas[chave] = (email, senha)
        return cli

    m.opo_user_a = user('opoa', 'opo', opo_id=m.opo_a['id'])
    m.opo_user_b = user('opob', 'opo', opo_id=m.opo_b['id'])
    m.coord_a1 = user('coorda1', 'edot_coord', edot_id=m.edot_a1['id'])
    m.membro_a1 = user('membroa1', 'edot_membro', edot_id=m.edot_a1['id'])
    m.coord_a2 = user('coorda2', 'edot_coord', edot_id=m.edot_a2['id'])
    m.coord_b1 = user('coordb1', 'edot_coord', edot_id=m.edot_b1['id'])
    m.membro_b1 = user('membrob1', 'edot_membro', edot_id=m.edot_b1['id'])
    return m


# ── Fábricas de dados (sempre com prefixo QA-) ───────────────────────────────

def novo_paciente(cli, edot_id, status='sedacao_continua', esperado=201, **extra):
    corpo = dict(nome='QA-' + uid()[:4].upper(), prontuario='QA-P' + uid(), edot_id=edot_id,
                 status=status)
    corpo.update(extra)
    r = cli.post('/patients/', json=corpo)
    assert r.status_code == esperado, r.text
    return r.json().get('paciente') if r.status_code == 201 else r


def fechar_rondas_abertas(cli):
    """Encerra as rondas abertas do próprio usuário. O servidor permite uma
    ronda aberta por usuário e EDOT (409 na segunda), e os usuários de `mundo`
    são compartilhados entre testes."""
    if not cli.id:
        return
    for pagina in range(1, 11):
        d = cli.get(f'/rounds/?per_page=100&page={pagina}').json()
        for r in d.get('rondas', []):
            if r['usuario_id'] == cli.id and not r['data_fim']:
                cli.post(f'/rounds/{r["id"]}/encerrar', json={})
        if pagina >= d.get('pages', 0):
            break


@pytest.fixture(autouse=True)
def _sem_rondas_abertas(request):
    """Antes de cada teste que usa `mundo`, encerra rondas abertas deixadas por
    testes anteriores pelos usuários compartilhados."""
    if 'mundo' in request.fixturenames:
        m = request.getfixturevalue('mundo')
        for chave in ('admin', 'coord_a1', 'membro_a1', 'coord_a2', 'coord_b1', 'membro_b1'):
            fechar_rondas_abertas(getattr(m, chave))
    yield


def nova_ronda(cli, edot_id=None, **extra):
    fechar_rondas_abertas(cli)
    corpo = dict(turno='plantao', observacoes='QA-ronda')
    if edot_id is not None:
        corpo['edot_id'] = edot_id
    corpo.update(extra)
    r = cli.post('/rounds/', json=corpo)
    assert r.status_code == 201, r.text
    return r.json()['ronda']


def nova_entrevista(cli, edot_id, **extra):
    corpo = dict(iniciais='QA', prontuario='QA-E' + uid(), edot_id=edot_id,
                 resultado='autorizacao', idade=50)
    corpo.update(extra)
    r = cli.post('/entrevistas/', json=corpo)
    assert r.status_code == 201, r.text
    return r.json()['entrevista']


@pytest.fixture
def fresh_user(mundo):
    """Usuário descartável (prefixo qa-tmp-) para testes que o desativam/alteram."""
    def _f(perfil='edot_membro', **extra):
        email = f'qa-tmp-{uid()}@qa.test'
        senha = 'QA-' + secrets.token_urlsafe(12)
        corpo = dict(nome='QA-tmp', email=email, senha=senha, perfil=perfil)
        if perfil in ('edot_membro', 'edot_coord'):
            corpo['edot_id'] = mundo.edot_a1['id']
        corpo.update(extra)
        r = mundo.admin.post('/admin/usuarios', json=corpo)
        assert r.status_code == 201, r.text
        return login(email, senha)
    return _f


@pytest.fixture
def edot_limpa(mundo):
    """EDOT nova e vazia (OPO A) com coord próprio — para contagens exatas.
    Cria 'QA-TMP-<id>' a cada uso (não há endpoint para apagar EDOTs)."""
    nome = f'QA-TMP-{uid()}'
    r = mundo.admin.post('/admin/edots', json={'nome': nome, 'sigla': 'QA-TMP', 'opo_id': mundo.opo_a['id']})
    assert r.status_code == 201, r.text
    e = r.json()['edot']
    e['coord'], _ = _garantir_usuario(mundo.admin, f'qa-tmp-{uid()}@qa.test', 'edot_coord', edot_id=e['id'])
    return e
