"""Endpoints operacionais restritos a cet_admin (PR #4)."""
import pytest

PROTEGIDOS = ['/rodar-migracao', '/rodar-seed', '/debug']


def test_health_publico(client):
    r = client.get('/health')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'ok'


@pytest.mark.parametrize('ep', PROTEGIDOS)
def test_sem_token_401(client, ep):
    assert client.get(ep).status_code == 401


@pytest.mark.parametrize('ep', PROTEGIDOS)
def test_token_invalido_401(client, ep):
    assert client.get(ep, headers={'Authorization': 'Bearer xxx'}).status_code == 401


@pytest.mark.parametrize('ep', ['/rodar-migracao', '/debug'])
def test_perfil_nao_admin_403(client, criar_usuario, login, ep):
    criar_usuario('membro@t', 'edot_membro')
    assert client.get(ep, headers=login('membro@t')).status_code == 403


@pytest.mark.parametrize('metodo', ['get', 'post'])
def test_cet_admin_acessa(client, criar_usuario, login, metodo):
    criar_usuario('admin@t', 'cet_admin')
    h = login('admin@t')
    assert getattr(client, metodo)('/rodar-migracao', headers=h).status_code == 200
    assert client.get('/debug', headers=h).status_code == 200


def test_admin_desativado_perde_acesso_com_token_antigo(app, client, criar_usuario, login):
    from models import db, Usuario
    uid = criar_usuario('admin@t', 'cet_admin')
    h = login('admin@t')
    with app.app_context():
        db.session.get(Usuario, uid).ativo = False
        db.session.commit()
    # O token antigo é recusado já na validação (revalidado no banco a cada requisição)
    assert client.get('/debug', headers=h).status_code == 401


def test_criar_admin_bootstrap_e_depois_protegido(client, criar_usuario, login):
    # Sem nenhum cet_admin: liberado para o bootstrap, com senha escolhida
    r = client.post('/criar-admin', json={'email': 'chefe@t', 'senha': 'uma-senha-longa'})
    assert r.status_code == 201
    login('chefe@t', 'uma-senha-longa')
    # Agora existe admin: sem login é 401, outro perfil é 403, admin recebe 409
    assert client.post('/criar-admin', json={'email': 'x@t', 'senha': 'outra-senha-longa'}).status_code == 401
    criar_usuario('membro@t', 'edot_membro')
    assert client.get('/criar-admin', headers=login('membro@t')).status_code == 403
    assert client.get('/criar-admin', headers=login('chefe@t', 'uma-senha-longa')).status_code == 409
