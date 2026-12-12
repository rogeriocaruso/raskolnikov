"""Testes SEM autenticação válida — seguros para o staging real:
não fazem login, não criam nem alteram dados (exceto /criar-admin, que só deve
recusar quando já existe admin).

    QA_BASE_URL=https://<staging> pytest qa -m publico
"""
import pytest
import requests

from conftest import BASE_URL, TIMEOUT

pytestmark = pytest.mark.publico

PROTEGIDOS = [
    ('GET', '/patients/'), ('POST', '/patients/'), ('GET', '/patients/1'),
    ('PUT', '/patients/1'), ('POST', '/patients/1/arquivar'), ('GET', '/patients/1/historico'),
    ('GET', '/rounds/'), ('POST', '/rounds/'), ('GET', '/rounds/1'), ('PUT', '/rounds/1'),
    ('POST', '/rounds/1/encerrar'),
    ('GET', '/stats/'), ('GET', '/stats/edots'),
    ('GET', '/admin/usuarios'), ('POST', '/admin/usuarios'), ('PUT', '/admin/usuarios/1'),
    ('POST', '/admin/usuarios/1/desativar'), ('GET', '/admin/edots'), ('POST', '/admin/edots'),
    ('GET', '/admin/opos'), ('GET', '/admin/setores'), ('POST', '/admin/setores'),
    ('GET', '/entrevistas/'), ('POST', '/entrevistas/'), ('GET', '/entrevistas/1'),
    ('PUT', '/entrevistas/1'), ('POST', '/entrevistas/1/arquivar'), ('GET', '/entrevistas/stats'),
    ('GET', '/reports/pacientes.csv'), ('GET', '/reports/rondas.xlsx'),
    ('GET', '/reports/tecidos.pdf'), ('GET', '/reports/dashboard.csv'),
    ('POST', '/auth/alterar-senha'),
]
OPERACIONAIS = [('GET', '/debug'), ('GET', '/rodar-migracao'), ('POST', '/rodar-migracao'),
                ('GET', '/rodar-seed'), ('POST', '/rodar-seed')]
PAGINAS = ['/', '/dashboard', '/ronda', '/paciente', '/entrevista', '/stats', '/admin',
           '/tutorial', '/treinamento']
JS = ['api.js', 'auth.js', 'dashboard.js', 'entrevista.js', 'filtros.js', 'paciente.js',
      'ronda.js', 'stats.js', 'admin.js']


def req(metodo, caminho, **kw):
    return requests.request(metodo, BASE_URL + caminho, timeout=TIMEOUT, **kw)


def test_health(base_url):
    r = req('GET', '/health')
    assert r.status_code == 200
    d = r.json()
    assert d['status'] == 'ok' and 'environment' in d and 'version' in d


@pytest.mark.parametrize('metodo,caminho', PROTEGIDOS)
def test_protegido_sem_token_401(base_url, metodo, caminho):
    assert req(metodo, caminho, json={}).status_code == 401


@pytest.mark.parametrize('metodo,caminho', PROTEGIDOS)
@pytest.mark.parametrize('token', ['lixo', 'a.b.c',
                                   'eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIiwicGVyZmlsIjoiY2V0X2FkbWluIn0.'])
def test_protegido_token_invalido_rejeitado(base_url, metodo, caminho, token):
    r = req(metodo, caminho, json={}, headers={'Authorization': f'Bearer {token}'})
    assert r.status_code in (401, 422), f'{r.status_code}: {r.text[:120]}'


@pytest.mark.parametrize('metodo,caminho', OPERACIONAIS)
def test_operacionais_exigem_login(base_url, metodo, caminho):
    assert req(metodo, caminho).status_code == 401


@pytest.mark.parametrize('metodo,caminho', OPERACIONAIS)
def test_operacionais_token_invalido(base_url, metodo, caminho):
    assert req(metodo, caminho, headers={'Authorization': 'Bearer a.b.c'}).status_code == 401


@pytest.mark.parametrize('metodo', ['GET', 'POST'])
def test_criar_admin_recusa_sem_login(base_url, metodo):
    """Com um cet_admin já existente, /criar-admin exige login."""
    r = req(metodo, '/criar-admin')
    assert r.status_code == 401, f'{r.status_code}: {r.text[:200]}'


@pytest.mark.parametrize('pagina', PAGINAS)
def test_paginas_frontend(base_url, pagina):
    r = req('GET', pagina)
    assert r.status_code == 200
    assert 'text/html' in r.headers['Content-Type']
    assert r.headers.get('Cache-Control') == 'no-cache'


@pytest.mark.parametrize('arq', JS)
def test_js_estatico(base_url, arq):
    r = req('GET', f'/static/js/{arq}')
    assert r.status_code == 200 and 'javascript' in r.headers['Content-Type']


def test_css_estatico(base_url):
    html = req('GET', '/').text
    import re
    for href in re.findall(r'href="(/static/css/[^"]+)"', html):
        assert req('GET', href).status_code == 200, href


def test_paginas_referenciam_recursos_existentes(base_url):
    """Todo <script src> / <link href> local das páginas deve existir (sem 404)."""
    import re
    faltando = []
    for p in PAGINAS:
        html = req('GET', p).text
        for ref in re.findall(r'(?:src|href)="(/static/[^"?#]+)', html):
            if req('GET', ref).status_code != 200:
                faltando.append((p, ref))
    assert not faltando, faltando


@pytest.mark.parametrize('caminho', ['/static/js/../../app.py', '/static/js/..%2f..%2fapp.py',
                                     '/static/css/..%2f..%2fconfig.py', '/static/js/%2e%2e/%2e%2e/app.py'])
def test_path_traversal_estatico(base_url, caminho):
    r = req('GET', caminho)
    assert r.status_code in (400, 404)
    assert 'SECRET_KEY' not in r.text and 'create_app' not in r.text


def test_login_json_malformado_400(base_url):
    """Não conta como tentativa de credencial: corpo malformado."""
    r = req('POST', '/auth/login', data='{"email":', headers={'Content-Type': 'application/json'})
    assert r.status_code == 400


def test_login_sem_campos_400(base_url):
    assert req('POST', '/auth/login', json={}).status_code == 400


def test_rota_inexistente_404(base_url):
    assert req('GET', '/nao-existe-qa').status_code == 404


# ── Cabeçalhos de segurança / CORS ───────────────────────────────────────────

def test_cors_nao_reflete_origem_arbitraria(base_url):
    """A API não deveria autorizar qualquer origem (Access-Control-Allow-Origin: *
    ou refletindo https://evil.example). Com CORS aberto, qualquer site pode
    chamar a API com um token obtido de outra forma e ler as respostas."""
    r = req('OPTIONS', '/patients/', headers={
        'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'GET',
        'Access-Control-Request-Headers': 'authorization'})
    acao = r.headers.get('Access-Control-Allow-Origin')
    assert acao not in ('*', 'https://evil.example'), f'ACAO={acao}'


def test_cabecalho_x_content_type_options(base_url):
    r = req('GET', '/')
    assert r.headers.get('X-Content-Type-Options', '').lower() == 'nosniff'


def test_cabecalho_anti_clickjacking(base_url):
    r = req('GET', '/')
    csp = r.headers.get('Content-Security-Policy', '')
    assert r.headers.get('X-Frame-Options') or 'frame-ancestors' in csp


def test_hsts_quando_https(base_url):
    if not BASE_URL.startswith('https'):
        pytest.skip('só se aplica a HTTPS')
    assert 'max-age' in req('GET', '/health').headers.get('Strict-Transport-Security', '')


def test_nao_expoe_versao_servidor(base_url):
    srv = req('GET', '/health').headers.get('Server', '')
    assert 'Werkzeug' not in srv and 'Python' not in srv
