"""Contagem automática de potenciais doadores no encerramento da ronda."""
import pytest


@pytest.fixture()
def cenario(app, criar_usuario):
    """EDOT com um membro, uma ronda aberta e uma segunda EDOT."""
    from models import db, OPO, EDOT, Ronda
    with app.app_context():
        opo = OPO(nome='OPO Teste', sigla='OPOT', estado='RS')
        db.session.add(opo)
        db.session.flush()
        e1 = EDOT(nome='EDOT 1', sigla='E1', hospital_nome='H1', opo_id=opo.id)
        e2 = EDOT(nome='EDOT 2', sigla='E2', hospital_nome='H2', opo_id=opo.id)
        db.session.add_all([e1, e2])
        db.session.commit()
        ids = {'edot': e1.id, 'edot2': e2.id}
    ids['membro'] = criar_usuario('membro@t', 'edot_membro', edot_id=ids['edot'])
    criar_usuario('membro2@t', 'edot_membro', edot_id=ids['edot2'])
    with app.app_context():
        r = Ronda(edot_id=ids['edot'], usuario_id=ids['membro'])
        db.session.add(r)
        db.session.commit()
        ids['ronda'] = r.id
    return ids


def _paciente(client, h, edot_id, pront, ronda_id=None, status='sedacao_continua'):
    body = {'nome': f'P{pront}', 'prontuario': pront, 'edot_id': edot_id, 'status': status}
    if ronda_id is not None:
        body['ronda_id'] = ronda_id
    return client.post('/patients/', json=body, headers=h)


def test_contagem_separa_novos_e_acompanhamento(app, client, login, cenario):
    h = login('membro@t')
    # 2 casos anteriores ativos + 1 anterior arquivado (não conta)
    assert _paciente(client, h, cenario['edot'], 'A1', status='acompanhamento').status_code == 201
    assert _paciente(client, h, cenario['edot'], 'A2').status_code == 201
    r = _paciente(client, h, cenario['edot'], 'A3', status='me_confirmado')
    client.post(f"/patients/{r.get_json()['paciente']['id']}/arquivar", headers=h)
    # 3 novos registrados na ronda
    for p in ('N1', 'N2', 'N3'):
        assert _paciente(client, h, cenario['edot'], p, ronda_id=cenario['ronda']).status_code == 201

    c = client.get(f"/rounds/{cenario['ronda']}", headers=h).get_json()['contagem_sugerida']
    assert c == {'novos': 3, 'acompanhamento': 2}


def test_pacientes_de_outra_edot_nao_contam(client, login, cenario):
    _paciente(client, login('membro2@t'), cenario['edot2'], 'X1')
    c = client.get(f"/rounds/{cenario['ronda']}", headers=login('membro@t')).get_json()['contagem_sugerida']
    assert c == {'novos': 0, 'acompanhamento': 0}


def test_encerrar_sem_valores_usa_contagem(client, login, cenario):
    h = login('membro@t')
    _paciente(client, h, cenario['edot'], 'A1')
    _paciente(client, h, cenario['edot'], 'N1', ronda_id=cenario['ronda'])
    r = client.post(f"/rounds/{cenario['ronda']}/encerrar", json={'leitos_visitados': 10}, headers=h)
    ronda = r.get_json()['ronda']
    assert (ronda['potenciais_novos'], ronda['potenciais_acompanhamento'], ronda['potenciais_encontrados']) == (1, 1, 2)


def test_encerrar_com_valores_editados(client, login, cenario):
    h = login('membro@t')
    _paciente(client, h, cenario['edot'], 'N1', ronda_id=cenario['ronda'])
    r = client.post(f"/rounds/{cenario['ronda']}/encerrar",
                    json={'potenciais_novos': 2, 'potenciais_acompanhamento': 5}, headers=h)
    ronda = r.get_json()['ronda']
    assert (ronda['potenciais_novos'], ronda['potenciais_acompanhamento'], ronda['potenciais_encontrados']) == (2, 5, 7)


def test_cliente_antigo_envia_so_total(client, login, cenario):
    r = client.post(f"/rounds/{cenario['ronda']}/encerrar",
                    json={'potenciais_encontrados': 4}, headers=login('membro@t'))
    ronda = r.get_json()['ronda']
    assert ronda['potenciais_encontrados'] == 4
    assert ronda['potenciais_novos'] is None


@pytest.mark.parametrize('valor', [-1, 'abc', 2.5, True])
def test_encerrar_rejeita_valor_invalido(client, login, cenario, valor):
    r = client.post(f"/rounds/{cenario['ronda']}/encerrar",
                    json={'potenciais_novos': valor, 'potenciais_acompanhamento': 0},
                    headers=login('membro@t'))
    assert r.status_code == 400


def test_vinculo_com_ronda_de_outra_edot_400(client, login, cenario):
    r = _paciente(client, login('membro2@t'), cenario['edot2'], 'X1', ronda_id=cenario['ronda'])
    assert r.status_code == 400


def test_vinculo_com_ronda_encerrada_409(client, login, cenario):
    h = login('membro@t')
    client.post(f"/rounds/{cenario['ronda']}/encerrar", json={}, headers=h)
    assert _paciente(client, h, cenario['edot'], 'N9', ronda_id=cenario['ronda']).status_code == 409


def test_migracao_adiciona_colunas_em_banco_existente(app):
    """Simula banco de produção anterior à mudança: colunas ausentes."""
    from sqlalchemy import inspect, text
    from app import _migrar_colunas
    from models import db
    with app.app_context():
        cols = [c['name'] for c in inspect(db.engine).get_columns('paciente') if c['name'] != 'ronda_id']
        with db.engine.begin() as conn:
            # SQLite não remove coluna com FK: recria a tabela sem ela
            conn.execute(text(f"CREATE TABLE paciente_antiga AS SELECT {', '.join(cols)} FROM paciente"))
            conn.execute(text('DROP TABLE paciente'))
            conn.execute(text('ALTER TABLE paciente_antiga RENAME TO paciente'))
            conn.execute(text('ALTER TABLE ronda DROP COLUMN potenciais_novos'))
            conn.execute(text('ALTER TABLE ronda DROP COLUMN potenciais_acompanhamento'))
        _migrar_colunas(db)
        cols_p = {c['name'] for c in inspect(db.engine).get_columns('paciente')}
        cols_r = {c['name'] for c in inspect(db.engine).get_columns('ronda')}
    assert 'ronda_id' in cols_p
    assert {'potenciais_novos', 'potenciais_acompanhamento'} <= cols_r

