"""Fluxo de status do possível doador (PR #3)."""
import pytest


@pytest.fixture()
def paciente(app, criar_usuario):
    from models import db, OPO, EDOT, Paciente
    with app.app_context():
        opo = OPO(nome='OPO Teste', sigla='OPOT', estado='RS')
        db.session.add(opo)
        db.session.flush()
        edot = EDOT(nome='EDOT Teste', sigla='EDT', hospital_nome='Hospital', opo_id=opo.id)
        db.session.add(edot)
        db.session.commit()
        edot_id = edot.id
    uid = criar_usuario('membro@t', 'edot_membro', edot_id=edot_id)
    with app.app_context():
        p = Paciente(nome='Teste', prontuario='123', edot_id=edot_id,
                     status='acompanhamento', created_by=uid)
        db.session.add(p)
        db.session.commit()
        return p.id


def test_status_novo_e_valido(client, login, paciente):
    h = login('membro@t')
    r = client.put(f'/patients/{paciente}', json={'status': 'pausar_acompanhamento'}, headers=h)
    assert r.status_code == 200
    assert r.get_json()['paciente']['status'] == 'pausar_acompanhamento'


def test_status_invalido_400(client, login, paciente):
    r = client.put(f'/patients/{paciente}', json={'status': 'nao_existe'}, headers=login('membro@t'))
    assert r.status_code == 400


def test_nao_arquiva_direto_de_acompanhamento(client, login, paciente):
    r = client.post(f'/patients/{paciente}/arquivar', headers=login('membro@t'))
    assert r.status_code == 409


def test_arquiva_a_partir_de_acompanhamento_pausado(client, login, paciente):
    h = login('membro@t')
    client.put(f'/patients/{paciente}', json={'status': 'pausar_acompanhamento'}, headers=h)
    r = client.post(f'/patients/{paciente}/arquivar', headers=h)
    assert r.status_code == 200
