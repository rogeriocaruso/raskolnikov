"""Endpoints operacionais: /health, /debug, /rodar-migracao, /rodar-seed, /criar-admin,
e páginas estáticas do frontend."""
import pytest

from conftest import Api

OPERACIONAIS = [('GET', '/debug'), ('GET', '/rodar-migracao'), ('POST', '/rodar-migracao'),
                ('GET', '/rodar-seed'), ('POST', '/rodar-seed')]


def test_health_publico(anon):
    r = anon.get('/health')
    assert r.status_code == 200
    d = r.json()
    assert d['status'] == 'ok' and 'environment' in d


@pytest.mark.parametrize('metodo,caminho', OPERACIONAIS)
def test_operacionais_exigem_login(anon, metodo, caminho):
    assert anon.req(metodo, caminho).status_code == 401


@pytest.mark.parametrize('metodo,caminho', OPERACIONAIS)
@pytest.mark.parametrize('perfil', ['opo_user_a', 'coord_a1', 'membro_a1'])
def test_operacionais_negam_nao_admin(mundo, metodo, caminho, perfil):
    assert getattr(mundo, perfil).req(metodo, caminho).status_code == 403


def test_debug_admin(admin):
    r = admin.get('/debug')
    assert r.status_code == 200
    assert r.json()['banco'] in ('postgresql', 'sqlite')


def test_rodar_migracao_idempotente(admin):
    r1 = admin.post('/rodar-migracao')
    r2 = admin.post('/rodar-migracao')
    assert r1.status_code == r2.status_code == 200
    assert r2.json()['cim_ok'] is True
    assert r1.json()['entrevista_familiar_colunas'] == r2.json()['entrevista_familiar_colunas']


def test_criar_admin_fechado_quando_ja_existe_admin(anon, mundo):
    assert anon.post('/criar-admin').status_code == 401
    assert mundo.coord_a1.post('/criar-admin').status_code == 403
    assert mundo.opo_user_a.get('/criar-admin').status_code == 403


def test_criar_admin_com_admin_logado_nao_duplica(admin):
    r = admin.post('/criar-admin')
    assert r.status_code == 200
    assert 'já existe' in r.json()['mensagem']


def test_token_de_admin_desativado_nao_acessa_operacionais(mundo, fresh_user):
    adm2 = fresh_user('cet_admin')
    assert adm2.get('/debug').status_code == 200
    assert mundo.admin.post(f'/admin/usuarios/{adm2.id}/desativar').status_code == 200
    assert adm2.get('/debug').status_code == 403


def test_credencial_padrao_admin_senha123_nao_esta_ativa(admin):
    """/rodar-seed não deveria (re)criar o usuário admin@cet.gov.br com a senha
    fixa 'senha123'. Se o admin padrão não existe (ex.: foi renomeado/removido em
    produção), o seed o recria com credencial pública. Aqui só verificamos que,
    após o seed, o login admin@cet.gov.br/senha123 NÃO funciona."""
    import requests
    from conftest import BASE_URL
    admin.post('/rodar-seed')
    r = requests.post(BASE_URL + '/auth/login',
                      json={'email': 'admin@cet.gov.br', 'senha': 'senha123'})
    assert r.status_code == 401, (
        'Credencial padrão admin@cet.gov.br/senha123 está ativa após o seed/bootstrap')


@pytest.mark.parametrize('pagina', ['/', '/dashboard', '/ronda', '/paciente', '/entrevista',
                                    '/stats', '/admin', '/tutorial', '/treinamento'])
def test_paginas_frontend(anon, pagina):
    r = anon.get(pagina)
    assert r.status_code == 200
    assert 'text/html' in r.headers['Content-Type']
    assert r.headers.get('Cache-Control') == 'no-cache'


@pytest.mark.parametrize('arq', ['api.js', 'auth.js', 'dashboard.js', 'entrevista.js',
                                 'filtros.js', 'paciente.js', 'ronda.js', 'stats.js', 'admin.js'])
def test_js_estatico(anon, arq):
    assert anon.get(f'/static/js/{arq}').status_code == 200


def test_path_traversal_estatico(anon):
    for c in ('/static/js/../../app.py', '/static/js/..%2f..%2fapp.py',
              '/static/css/..%2f..%2fconfig.py'):
        r = anon.get(c)
        assert r.status_code in (400, 404), c
        assert 'SECRET_KEY' not in r.text
