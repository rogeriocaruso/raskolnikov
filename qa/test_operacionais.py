"""Endpoints operacionais com login: /debug, /rodar-migracao, /rodar-seed, /criar-admin.
(Os testes sem autenticação estão em test_publico.py.)"""
import pytest
import requests

from conftest import BASE_URL, requer_bootstrap

OPERACIONAIS = [('GET', '/debug'), ('GET', '/rodar-migracao'), ('POST', '/rodar-migracao'),
                ('GET', '/rodar-seed'), ('POST', '/rodar-seed')]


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


@requer_bootstrap
def test_rodar_seed_idempotente(admin):
    antes = len(admin.get('/admin/edots').json()['edots'])
    r = admin.post('/rodar-seed')
    assert r.status_code == 200
    assert len(admin.get('/admin/edots').json()['edots']) == antes


def test_criar_admin_nao_admin_403(mundo):
    assert mundo.coord_a1.post('/criar-admin').status_code == 403
    assert mundo.opo_user_a.get('/criar-admin').status_code == 403


@requer_bootstrap
def test_criar_admin_com_admin_logado_nao_duplica(admin):
    """Com um cet_admin ativo, /criar-admin não cria nada: responde 409."""
    r = admin.post('/criar-admin', json={'email': 'qa-dup@local', 'senha': 'senha-longa-qa'})
    assert r.status_code == 409


def test_token_de_admin_desativado_nao_acessa_operacionais(mundo, fresh_user):
    adm2 = fresh_user('cet_admin')
    assert adm2.get('/debug').status_code == 200
    assert mundo.admin.post(f'/admin/usuarios/{adm2.id}/desativar').status_code == 200
    # Token revalidado no banco: sessão de usuário desativado é recusada (401)
    assert adm2.get('/debug').status_code in (401, 403)


def test_credencial_padrao_admin_senha123_nao_esta_ativa(admin):
    """/criar-admin e o seed criam admin@cet.gov.br com a senha fixa 'senha123'
    (pública no código) e nada obriga a trocá-la. O login admin@cet.gov.br/senha123
    NÃO deveria funcionar. (Uma tentativa de login.)"""
    r = requests.post(BASE_URL + '/auth/login',
                      json={'email': 'admin@cet.gov.br', 'senha': 'senha123'})
    assert r.status_code == 401, (
        'Credencial padrão admin@cet.gov.br/senha123 está ativa após o seed/bootstrap')
