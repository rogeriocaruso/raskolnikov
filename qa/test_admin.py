"""Gestão de usuários, EDOTs e setores: escalonamento de privilégio e validação."""
import secrets

import pytest

from conftest import login, uid

_CRIADOS = []
SENHA = 'QA-' + secrets.token_urlsafe(12)  # senha aleatória p/ usuários criados aqui


@pytest.fixture(autouse=True, scope='module')
def _desativar_criados(mundo):
    """Ao fim do módulo, desativa os usuários 'vítima' criados aqui (inclusive cet_admin)."""
    yield
    for uid_ in _CRIADOS:
        mundo.admin.post(f'/admin/usuarios/{uid_}/desativar')


def _novo(mundo, perfil='edot_membro', edot=None, **extra):
    email = f'qa-tmp-{uid()}@qa.test'
    senha = 'QA-' + secrets.token_urlsafe(12)
    corpo = dict(nome='QA-vitima', email=email, senha=senha, perfil=perfil)
    if edot is not None:
        corpo['edot_id'] = edot['id']
    corpo.update(extra)
    r = mundo.admin.post('/admin/usuarios', json=corpo)
    assert r.status_code == 201, r.text
    u = r.json()['usuario']
    u['_senha'] = senha
    _CRIADOS.append(u['id'])
    return u


# ── Escalonamento de privilégio ──────────────────────────────────────────────

def test_edot_coord_nao_altera_senha_de_cet_admin(mundo):
    """CRÍTICO: edot_coord não pode trocar a senha de um cet_admin (account takeover)."""
    vitima = _novo(mundo, 'cet_admin')
    r = mundo.coord_a1.put(f'/admin/usuarios/{vitima["id"]}', json={'senha': 'QA-' + secrets.token_urlsafe(12)})
    assert r.status_code == 403, f'coord alterou usuário cet_admin: {r.status_code}'
    # Confirma que a senha original continua valendo
    login(vitima['email'], vitima['_senha'])


def test_edot_coord_nao_desativa_cet_admin(mundo):
    vitima = _novo(mundo, 'cet_admin')
    r = mundo.coord_a1.post(f'/admin/usuarios/{vitima["id"]}/desativar')
    assert r.status_code == 403, f'coord desativou cet_admin: {r.status_code}'


def test_edot_coord_nao_altera_usuario_de_outra_edot(mundo):
    vitima = _novo(mundo, 'edot_membro', mundo.edot_b1)
    r = mundo.coord_a1.put(f'/admin/usuarios/{vitima["id"]}', json={'nome': 'QA-renomeado', 'ativo': False})
    assert r.status_code == 403, f'coord A1 alterou usuário da B1: {r.status_code}'


def test_edot_coord_nao_desativa_usuario_de_outra_edot(mundo):
    vitima = _novo(mundo, 'edot_membro', mundo.edot_b1)
    r = mundo.coord_a1.post(f'/admin/usuarios/{vitima["id"]}/desativar')
    assert r.status_code == 403


def test_edot_coord_nao_altera_usuario_opo(mundo):
    vitima = _novo(mundo, 'opo', opo_id=mundo.opo_a['id'])
    r = mundo.coord_a1.put(f'/admin/usuarios/{vitima["id"]}', json={'senha': 'x' * 8})
    assert r.status_code == 403


def test_opo_nao_altera_usuario_de_outra_opo(mundo):
    vitima = _novo(mundo, 'edot_membro', mundo.edot_b1)
    assert mundo.opo_user_a.put(f'/admin/usuarios/{vitima["id"]}', json={'nome': 'QA-x'}).status_code == 403
    assert mundo.opo_user_a.post(f'/admin/usuarios/{vitima["id"]}/desativar').status_code == 403


def test_opo_nao_altera_cet_admin(mundo):
    vitima = _novo(mundo, 'cet_admin')
    assert mundo.opo_user_a.put(f'/admin/usuarios/{vitima["id"]}', json={'senha': 'x' * 8}).status_code == 403


def test_nao_admin_nao_muda_perfil(mundo):
    vitima = _novo(mundo, 'edot_membro', mundo.edot_a1)
    mundo.coord_a1.put(f'/admin/usuarios/{vitima["id"]}', json={'perfil': 'cet_admin',
                                                               'edot_id': mundo.edot_b1['id']})
    u = [x for x in mundo.admin.get('/admin/usuarios').json()['usuarios'] if x['id'] == vitima['id']][0]
    assert u['perfil'] == 'edot_membro' and u['edot_id'] == mundo.edot_a1['id']


def test_membro_nao_gerencia_usuarios(mundo):
    assert mundo.membro_a1.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@x', 'senha': SENHA,
                                                         'perfil': 'edot_membro'}).status_code == 403
    assert mundo.membro_a1.put(f'/admin/usuarios/{mundo.coord_a1.id}', json={'nome': 'QA-x'}).status_code == 403


@pytest.mark.parametrize('perfil_novo', ['cet_admin', 'opo'])
def test_coord_nao_cria_perfil_superior(mundo, perfil_novo):
    r = mundo.coord_a1.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test',
                                                     'senha': SENHA, 'perfil': perfil_novo})
    assert r.status_code == 403


def test_coord_cria_membro_sempre_na_propria_edot(mundo):
    r = mundo.coord_a1.post('/admin/usuarios', json={
        'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test', 'senha': SENHA,
        'perfil': 'edot_membro', 'edot_id': mundo.edot_b1['id']})
    assert r.status_code == 201
    assert r.json()['usuario']['edot_id'] == mundo.edot_a1['id']


def test_coord_nao_atribui_opo_id_ao_criar(mundo):
    """edot_coord não deveria conseguir gravar opo_id arbitrário no usuário criado."""
    r = mundo.coord_a1.post('/admin/usuarios', json={
        'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test', 'senha': SENHA,
        'perfil': 'edot_membro', 'opo_id': mundo.opo_b['id']})
    assert r.status_code in (201, 400, 403)
    if r.status_code == 201:
        assert r.json()['usuario']['opo_id'] in (None, mundo.opo_a['id']), r.json()['usuario']


def test_opo_cria_apenas_em_edot_da_propria_opo(mundo):
    base = dict(nome='QA-x', senha=SENHA, perfil='edot_coord')
    assert mundo.opo_user_a.post('/admin/usuarios', json=dict(base, email=f'qa-tmp-{uid()}@qa.test',
                                                              edot_id=mundo.edot_b1['id'])).status_code == 403
    assert mundo.opo_user_a.post('/admin/usuarios', json=dict(base, email=f'qa-tmp-{uid()}@qa.test',
                                                              edot_id=mundo.edot_a1['id'])).status_code == 201


def test_opo_cria_edot_somente_na_propria_opo(mundo):
    r = mundo.opo_user_a.post('/admin/edots', json={'nome': f'QA-TMP-{uid()}', 'sigla': 'QX',
                                                    'opo_id': mundo.opo_b['id']})
    assert r.status_code == 201
    assert r.json()['edot']['opo_id'] == mundo.opo_a['id']


@pytest.mark.parametrize('perfil', ['coord_a1', 'membro_a1'])
def test_edot_nao_cria_edot(mundo, perfil):
    assert getattr(mundo, perfil).post('/admin/edots', json={'nome': 'QA-x', 'sigla': 'x'}).status_code == 403


# ── Validação ────────────────────────────────────────────────────────────────

def test_email_duplicado_409(mundo):
    email = mundo.senhas['membroa1'][0]
    r = mundo.admin.post('/admin/usuarios', json={'nome': 'QA-x', 'email': email.upper(), 'senha': SENHA,
                                                  'perfil': 'edot_membro', 'edot_id': mundo.edot_a1['id']})
    assert r.status_code == 409


@pytest.mark.parametrize('corpo', [
    {}, {'nome': 'QA-x'}, {'nome': 'QA-x', 'email': 'y', 'senha': 'z', 'perfil': 'root'},
])
def test_criar_usuario_invalido_400(mundo, corpo):
    assert mundo.admin.post('/admin/usuarios', json=corpo).status_code == 400


@pytest.mark.parametrize('extra', [
    {'edot_id': 999999999},
    {'edot_id': 'abc'},
    {'opo_id': 999999999},
    {'nome': 'N' * 500},
    {'email': 123},
    {'nome': ['lista']},
])
def test_criar_usuario_entradas_ruins_sem_500(mundo, extra):
    """Entradas inválidas devem dar 400/409, nunca 500."""
    corpo = dict(nome='QA-x', email=f'qa-tmp-{uid()}@qa.test', senha=SENHA, perfil='edot_membro')
    corpo.update(extra)
    r = mundo.admin.post('/admin/usuarios', json=corpo)
    assert r.status_code in (400, 409), f'{r.status_code}: {r.text[:200]}'


def test_criar_usuario_senha_curta_rejeitada(mundo):
    """/auth/alterar-senha exige >= 6 caracteres; a criação/edição de usuário deveria seguir a mesma regra."""
    r = mundo.admin.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test', 'senha': '1',
                                                  'perfil': 'edot_membro', 'edot_id': mundo.edot_a1['id']})
    assert r.status_code == 400


def test_criar_usuario_email_invalido_rejeitado(mundo):
    r = mundo.admin.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-nao-e-email-{uid()}', 'senha': SENHA,
                                                  'perfil': 'edot_membro', 'edot_id': mundo.edot_a1['id']})
    assert r.status_code == 400


def test_usuario_edot_sem_edot_id_rejeitado(mundo):
    """Um edot_coord/edot_membro sem edot_id (ou opo sem opo_id) fica inutilizável."""
    r = mundo.admin.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test',
                                                  'senha': SENHA, 'perfil': 'edot_coord'})
    r2 = mundo.admin.post('/admin/usuarios', json={'nome': 'QA-x', 'email': f'qa-tmp-{uid()}@qa.test',
                                                   'senha': SENHA, 'perfil': 'opo'})
    assert r.status_code == 400 and r2.status_code == 400, (r.status_code, r2.status_code)


@pytest.mark.parametrize('corpo', [{'edot_id': 999999999}, {'edot_id': 'abc'}, {'nome': None},
                                   {'perfil': 'root'}])
def test_atualizar_usuario_entradas_ruins_sem_500(mundo, corpo):
    vitima = _novo(mundo, 'edot_membro', mundo.edot_a1)
    r = mundo.admin.put(f'/admin/usuarios/{vitima["id"]}', json=corpo)
    assert r.status_code in (400, 409), f'{r.status_code}: {r.text[:200]}'


@pytest.mark.parametrize('corpo', [{'nome': 'QA-x', 'sigla': 'y', 'opo_id': 999999999},
                                   {'nome': 'QA-x', 'sigla': 'y', 'opo_id': 'abc'},
                                   {'nome': 'QA-' + 'x' * 300, 'sigla': 'y', 'opo_id': 'OPO_A'},
                                   {'nome': 'QA-x', 'sigla': 123, 'opo_id': 'OPO_A'}])
def test_criar_edot_entradas_ruins_sem_500(mundo, corpo):
    corpo = {k: (mundo.opo_a['id'] if v == 'OPO_A' else v) for k, v in corpo.items()}
    r = mundo.admin.post('/admin/edots', json=corpo)
    assert r.status_code in (400, 409), f'{r.status_code}: {r.text[:200]}'


@pytest.mark.parametrize('corpo', [{'nome': 'QA-x', 'edot_id': 999999999},
                                   {'nome': 'QA-x', 'edot_id': 'abc'},
                                   {'nome': 'QA-' + 'x' * 300, 'edot_id': 'EDOT_A1'}])
def test_criar_setor_entradas_ruins_sem_500(mundo, corpo):
    corpo = {k: (mundo.edot_a1['id'] if v == 'EDOT_A1' else v) for k, v in corpo.items()}
    r = mundo.admin.post('/admin/setores', json=corpo)
    assert r.status_code in (400, 409), f'{r.status_code}: {r.text[:200]}'


def test_listar_setores_sem_edot_admin(mundo):
    r = mundo.admin.get('/admin/setores')
    assert r.status_code == 200


def test_desativar_proprio_admin_bloqueado(mundo, fresh_user):
    """Um cet_admin não deveria conseguir desativar a si mesmo (risco de lockout)."""
    adm = fresh_user('cet_admin')
    r = adm.post(f'/admin/usuarios/{adm.id}/desativar')
    assert r.status_code in (400, 403, 409), f'admin se auto-desativou: {r.status_code}'
