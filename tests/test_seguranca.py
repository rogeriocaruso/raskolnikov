"""Correções de segurança do relatório de QA (PR A): C1, A3, A4, A5."""
import pytest

from models import db, Usuario, OPO, EDOT


@pytest.fixture()
def mundo(app, criar_usuario):
    """2 OPOs, cada uma com 1 EDOT; usuários de cada perfil."""
    with app.app_context():
        opo1, opo2 = OPO(nome='OPO 1', sigla='O1', estado='RS'), OPO(nome='OPO 2', sigla='O2', estado='RS')
        db.session.add_all([opo1, opo2])
        db.session.flush()
        e1 = EDOT(nome='H1', sigla='H1', hospital_nome='H1', opo_id=opo1.id)
        e2 = EDOT(nome='H2', sigla='H2', hospital_nome='H2', opo_id=opo2.id)
        e1b = EDOT(nome='H1B', sigla='H1B', hospital_nome='H1B', opo_id=opo1.id)
        db.session.add_all([e1, e2, e1b])
        db.session.commit()
        ids = dict(opo1=opo1.id, opo2=opo2.id, e1=e1.id, e2=e2.id, e1b=e1b.id)
    ids['admin'] = criar_usuario('admin@t', 'cet_admin')
    ids['opo'] = criar_usuario('opo@t', 'opo', opo_id=ids['opo1'])
    ids['coord1'] = criar_usuario('coord1@t', 'edot_coord', edot_id=ids['e1'], opo_id=ids['opo1'])
    ids['membro1'] = criar_usuario('membro1@t', 'edot_membro', edot_id=ids['e1'], opo_id=ids['opo1'])
    ids['membro1b'] = criar_usuario('membro1b@t', 'edot_membro', edot_id=ids['e1b'], opo_id=ids['opo1'])
    ids['membro2'] = criar_usuario('membro2@t', 'edot_membro', edot_id=ids['e2'], opo_id=ids['opo2'])
    return ids


def _senha_de(app, uid, senha):
    with app.app_context():
        return db.session.get(Usuario, uid).check_senha(senha)


# ── C1: escopo em /admin/usuarios ────────────────────────────────────────────

@pytest.mark.parametrize('alvo', ['admin', 'opo', 'membro1b', 'membro2'])
def test_coord_nao_altera_fora_da_propria_edot(app, client, login, mundo, alvo):
    h = login('coord1@t')
    uid = mundo[alvo]
    r = client.put(f'/admin/usuarios/{uid}', headers=h, json={'senha': 'tomada-de-conta'})
    assert r.status_code == 403
    assert not _senha_de(app, uid, 'tomada-de-conta')
    assert client.post(f'/admin/usuarios/{uid}/desativar', headers=h).status_code == 403


def test_coord_altera_membro_da_propria_edot(client, login, mundo):
    h = login('coord1@t')
    r = client.put(f"/admin/usuarios/{mundo['membro1']}", headers=h, json={'nome': 'Novo'})
    assert r.status_code == 200
    assert client.post(f"/admin/usuarios/{mundo['membro1']}/desativar", headers=h).status_code == 200


@pytest.mark.parametrize('alvo,esperado', [
    ('admin', 403), ('membro2', 403), ('membro1', 200), ('membro1b', 200),
])
def test_opo_so_altera_edots_da_propria_opo(client, login, mundo, alvo, esperado):
    h = login('opo@t')
    r = client.put(f'/admin/usuarios/{mundo[alvo]}', headers=h, json={'nome': 'X'})
    assert r.status_code == esperado


def test_opo_nao_altera_cet_admin_mesmo_com_edot_da_opo(app, client, login, mundo, criar_usuario):
    uid = criar_usuario('admin2@t', 'cet_admin', edot_id=mundo['e1'])
    h = login('opo@t')
    assert client.put(f'/admin/usuarios/{uid}', headers=h, json={'senha': 'xxxxxxxx'}).status_code == 403


def test_ninguem_desativa_a_si_mesmo(client, login, mundo):
    h = login('admin@t')
    assert client.post(f"/admin/usuarios/{mundo['admin']}/desativar", headers=h).status_code == 400
    assert client.put(f"/admin/usuarios/{mundo['admin']}", headers=h, json={'ativo': False}).status_code == 400


def test_admin_continua_gerenciando_qualquer_um(client, login, mundo):
    h = login('admin@t')
    for alvo in ('opo', 'membro2', 'coord1'):
        assert client.put(f'/admin/usuarios/{mundo[alvo]}', headers=h, json={'nome': 'Y'}).status_code == 200


def test_coord_cria_usuario_com_opo_da_propria_edot(app, client, login, mundo):
    h = login('coord1@t')
    r = client.post('/admin/usuarios', headers=h, json={
        'nome': 'N', 'email': 'novo@t', 'senha': 'senha-nova', 'perfil': 'edot_membro',
        'opo_id': mundo['opo2'], 'edot_id': mundo['e2']})
    assert r.status_code == 201
    u = r.get_json()['usuario']
    assert u['edot_id'] == mundo['e1'] and u['opo_id'] == mundo['opo1']


# ── A4: token revalidado no banco ────────────────────────────────────────────

def test_usuario_desativado_perde_acesso_na_hora(app, client, login, mundo):
    h = login('membro1@t')
    assert client.get('/patients/', headers=h).status_code == 200
    with app.app_context():
        db.session.get(Usuario, mundo['membro1']).ativo = False
        db.session.commit()
    assert client.get('/patients/', headers=h).status_code == 401


def test_admin_desativado_nao_cria_usuarios(app, client, login, mundo):
    h = login('admin@t')
    with app.app_context():
        db.session.get(Usuario, mundo['admin']).ativo = False
        db.session.commit()
    r = client.post('/admin/usuarios', headers=h, json={
        'nome': 'N', 'email': 'z@t', 'senha': 'senha-nova', 'perfil': 'cet_admin'})
    assert r.status_code == 401


def test_troca_de_edot_invalida_token_antigo(app, client, login, mundo):
    h = login('membro1@t')
    with app.app_context():
        db.session.get(Usuario, mundo['membro1']).edot_id = mundo['e2']
        db.session.commit()
    assert client.get('/patients/', headers=h).status_code == 401


def test_rebaixamento_invalida_token_antigo(app, client, login, mundo):
    h = login('coord1@t')
    with app.app_context():
        db.session.get(Usuario, mundo['coord1']).perfil = 'edot_membro'
        db.session.commit()
    assert client.get('/admin/usuarios', headers=h).status_code == 401


# ── A3: turno validado na correção da ronda ──────────────────────────────────

def test_corrigir_ronda_rejeita_turno_invalido(client, login, mundo):
    hm = login('membro1@t')
    rid = client.post('/rounds/', headers=hm, json={'turno': 'manha'}).get_json()['ronda']['id']
    assert client.post(f'/rounds/{rid}/encerrar', headers=hm, json={}).status_code == 200
    ha = login('admin@t')
    r = client.put(f'/rounds/{rid}', headers=ha, json={'turno': '<style onload=alert(1)>'})
    assert r.status_code == 400
    assert client.put(f'/rounds/{rid}', headers=ha, json={'turno': 'noite'}).status_code == 200


# ── A5: sem senha fixa ───────────────────────────────────────────────────────

def test_criar_admin_exige_senha_e_nao_usa_padrao(client):
    assert client.get('/criar-admin').status_code == 200          # instruções
    assert client.post('/criar-admin').status_code == 400          # sem corpo
    assert client.post('/criar-admin', json={'email': 'a@t', 'senha': 'curta'}).status_code == 400
    r = client.post('/auth/login', json={'email': 'admin@cet.gov.br', 'senha': 'senha123'})
    assert r.status_code == 401


def test_seed_nao_cria_admin(app, monkeypatch):
    import seed as seed_mod
    monkeypatch.setattr(seed_mod, 'create_app', lambda *a, **k: app)
    seed_mod.seed()
    with app.app_context():
        assert Usuario.query.filter_by(perfil='cet_admin').count() == 0
        assert Usuario.query.filter_by(email='admin@cet.gov.br').first() is None
