"""Regras de negócio do PR C do plano de QA (qa/RELATORIO.md: B1, B2, M1, M8, M11
e os dois pontos de ronda da seção 3)."""
from datetime import datetime, timedelta

import pytest


@pytest.fixture()
def edot(app, criar_usuario):
    from models import db, OPO, EDOT
    with app.app_context():
        opo = OPO(nome='OPO Teste', sigla='OPOT', estado='RS')
        db.session.add(opo)
        db.session.flush()
        e = EDOT(nome='EDOT Teste', sigla='EDT', hospital_nome='Hospital', opo_id=opo.id)
        db.session.add(e)
        db.session.commit()
        ids = {'edot': e.id, 'opo': opo.id}
    criar_usuario('coord@t', 'edot_coord', edot_id=ids['edot'], opo_id=ids['opo'])
    criar_usuario('membro@t', 'edot_membro', edot_id=ids['edot'], opo_id=ids['opo'])
    criar_usuario('opo@t', 'opo', opo_id=ids['opo'])
    return ids['edot']


def _criar(client, h, edot, **extra):
    corpo = {'nome': 'AB', 'prontuario': 'P1', 'edot_id': edot, **extra}
    return client.post('/patients/', json=corpo, headers=h)


# ── B1: status default ──────────────────────────────────────────────────────

def test_criar_sem_status_usa_sedacao_continua(client, login, edot):
    r = _criar(client, login('membro@t'), edot)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['paciente']['status'] == 'sedacao_continua'


def test_criar_com_status_arquivado_400(client, login, edot):
    assert _criar(client, login('membro@t'), edot, status='arquivado').status_code == 400


# ── M1: máquina de estados ──────────────────────────────────────────────────

@pytest.mark.parametrize('de,para', [
    ('sedacao_continua', 'me_com_doacao'),
    ('me_com_doacao', 'sedacao_continua'),
    ('me_naf', 'me_com_doacao'),
    ('pcr_antes_doacao', 'protocolo_me'),
    ('sedacao_continua', 'me_confirmado'),
])
def test_transicao_invalida_409(client, login, edot, de, para):
    h = login('membro@t')
    pid = _criar(client, h, edot, status=de).get_json()['paciente']['id']
    r = client.put(f'/patients/{pid}', json={'status': para}, headers=h)
    assert r.status_code == 409
    assert 'não permitida' in r.get_json()['erro']


def test_transicao_invalida_nao_grava_outros_campos(client, login, edot):
    h = login('membro@t')
    pid = _criar(client, h, edot).get_json()['paciente']['id']
    client.put(f'/patients/{pid}', json={'observacoes': 'x', 'status': 'me_com_doacao'}, headers=h)
    p = client.get(f'/patients/{pid}', headers=h).get_json()['paciente']
    assert p['observacoes'] is None and p['status'] == 'sedacao_continua'


def test_put_status_arquivado_400(client, login, edot):
    h = login('membro@t')
    pid = _criar(client, h, edot).get_json()['paciente']['id']
    assert client.put(f'/patients/{pid}', json={'status': 'arquivado'}, headers=h).status_code == 400


def test_fluxo_completo_permitido(client, login, edot):
    h = login('membro@t')
    pid = _criar(client, h, edot).get_json()['paciente']['id']
    for s in ('sedacao_pausada', 'acompanhamento', 'sedacao_continua', 'sedacao_pausada',
              'protocolo_me', 'me_confirmado', 'me_com_doacao'):
        r = client.put(f'/patients/{pid}', json={'status': s}, headers=h)
        assert r.status_code == 200, (s, r.get_json())


def test_mesmo_status_e_aceito(client, login, edot):
    """O formulário de edição sempre reenvia o status atual."""
    h = login('membro@t')
    pid = _criar(client, h, edot, status='me_naf').get_json()['paciente']['id']
    r = client.put(f'/patients/{pid}', json={'status': 'me_naf', 'observacoes': 'ok'}, headers=h)
    assert r.status_code == 200


# ── B2: mensagem do /arquivar ───────────────────────────────────────────────

def test_mensagem_arquivar_lista_status_atuais(client, login, edot):
    h = login('membro@t')
    pid = _criar(client, h, edot).get_json()['paciente']['id']
    msg = client.post(f'/patients/{pid}/arquivar', json={}, headers=h).get_json()['erro']
    assert 'Acompanhamento Pausado' in msg and 'PCR' in msg and 'Sem Doação' not in msg


# ── M8: recadastro e desarquivar ────────────────────────────────────────────

def test_recadastro_apos_arquivar(client, login, edot):
    h = login('membro@t')
    pid = _criar(client, h, edot, status='me_cim').get_json()['paciente']['id']
    assert client.post(f'/patients/{pid}/arquivar', json={}, headers=h).status_code == 200
    r = _criar(client, h, edot)
    assert r.status_code == 201, r.get_json()


def test_duplicado_ativo_continua_409(client, login, edot):
    h = login('membro@t')
    assert _criar(client, h, edot).status_code == 201
    assert _criar(client, h, edot).status_code == 409


def test_desarquivar_volta_ao_status_anterior(client, login, edot):
    h = login('coord@t')
    pid = _criar(client, h, edot, status='me_naf').get_json()['paciente']['id']
    client.post(f'/patients/{pid}/arquivar', json={}, headers=h)
    r = client.post(f'/patients/{pid}/desarquivar', json={'motivo': 'engano'}, headers=h)
    assert r.status_code == 200, r.get_json()
    p = r.get_json()['paciente']
    assert p['arquivado'] is False and p['status'] == 'me_naf'


def test_desarquivar_apos_transicoes(client, login, edot):
    h = login('coord@t')
    pid = _criar(client, h, edot, status='me_confirmado').get_json()['paciente']['id']
    client.put(f'/patients/{pid}', json={'status': 'me_com_doacao'}, headers=h)
    client.post(f'/patients/{pid}/arquivar', json={}, headers=h)
    p = client.post(f'/patients/{pid}/desarquivar', json={}, headers=h).get_json()['paciente']
    assert p['status'] == 'me_com_doacao'


@pytest.mark.parametrize('email', ['membro@t', 'opo@t'])
def test_desarquivar_so_coord(client, login, edot, email):
    hc = login('coord@t')
    pid = _criar(client, hc, edot, status='me_naf').get_json()['paciente']['id']
    client.post(f'/patients/{pid}/arquivar', json={}, headers=hc)
    assert client.post(f'/patients/{pid}/desarquivar', json={}, headers=login(email)).status_code == 403


def test_desarquivar_com_recadastro_ativo_409(client, login, edot):
    h = login('coord@t')
    pid = _criar(client, h, edot, status='me_naf').get_json()['paciente']['id']
    client.post(f'/patients/{pid}/arquivar', json={}, headers=h)
    assert _criar(client, h, edot).status_code == 201
    assert client.post(f'/patients/{pid}/desarquivar', json={}, headers=h).status_code == 409


def test_desarquivar_paciente_ativo_409(client, login, edot):
    h = login('coord@t')
    pid = _criar(client, h, edot).get_json()['paciente']['id']
    assert client.post(f'/patients/{pid}/desarquivar', json={}, headers=h).status_code == 409


# ── Rondas: OPO não encerra; uma ronda aberta por usuário/EDOT ──────────────

def test_opo_nao_encerra_ronda(client, login, edot):
    rid = client.post('/rounds/', json={}, headers=login('coord@t')).get_json()['ronda']['id']
    assert client.post(f'/rounds/{rid}/encerrar', json={}, headers=login('opo@t')).status_code == 403


def test_segunda_ronda_aberta_409_e_libera_apos_encerrar(client, login, edot):
    h = login('membro@t')
    rid = client.post('/rounds/', json={}, headers=h).get_json()['ronda']['id']
    r = client.post('/rounds/', json={}, headers=h)
    assert r.status_code == 409 and r.get_json()['ronda_id'] == rid
    # Outro usuário da mesma EDOT pode abrir a sua.
    assert client.post('/rounds/', json={}, headers=login('coord@t')).status_code == 201
    client.post(f'/rounds/{rid}/encerrar', json={}, headers=h)
    assert client.post('/rounds/', json={}, headers=h).status_code == 201


def _ronda_aberta_antiga(app, email, edot, horas):
    from models import db, Ronda, Usuario
    with app.app_context():
        uid = Usuario.query.filter_by(email=email).first().id
        r = Ronda(edot_id=edot, usuario_id=uid, turno='plantao',
                  data_inicio=datetime.utcnow() - timedelta(hours=horas))
        db.session.add(r)
        db.session.commit()
        return r.id


def test_ronda_esquecida_ha_mais_de_12h_nao_trava(app, client, login, edot):
    _ronda_aberta_antiga(app, 'membro@t', edot, horas=13)
    assert client.post('/rounds/', json={}, headers=login('membro@t')).status_code == 201


def test_ronda_aberta_ha_menos_de_12h_trava(app, client, login, edot):
    rid = _ronda_aberta_antiga(app, 'membro@t', edot, horas=11)
    r = client.post('/rounds/', json={}, headers=login('membro@t'))
    assert r.status_code == 409 and r.get_json()['ronda_id'] == rid


def test_ronda_esquecida_continua_encerravel(app, client, login, edot):
    rid = _ronda_aberta_antiga(app, 'membro@t', edot, horas=72)
    h = login('membro@t')
    assert client.post('/rounds/', json={}, headers=h).status_code == 201
    assert client.post(f'/rounds/{rid}/encerrar', json={}, headers=h).status_code == 200


# ── M11: mesmo período em todos os indicadores ──────────────────────────────

def test_stats_sem_filtro_usa_periodo_completo(app, client, login, edot):
    from models import db, Ronda, Paciente, Usuario
    with app.app_context():
        uid = Usuario.query.filter_by(email='membro@t').first().id
        antigo = datetime.utcnow() - timedelta(days=60)
        db.session.add(Ronda(edot_id=edot, usuario_id=uid, turno='manha', data_inicio=antigo,
                             data_fim=antigo, leitos_visitados=4))
        db.session.add(Paciente(nome='X', prontuario='X1', edot_id=edot, status='sedacao_continua',
                                created_by=uid, created_at=antigo))
        db.session.commit()
    h = login('membro@t')
    d = client.get('/stats/', headers=h).get_json()
    assert d['possiveis_doadores'] == 1 and d['rondas_no_periodo'] == 1 and d['total_leitos_visitados'] == 4
    d30 = client.get('/stats/?dias=30', headers=h).get_json()
    assert d30['possiveis_doadores'] == 0 and d30['rondas_no_periodo'] == 0
    assert d30['pacientes_por_status'] == {} and d30['periodo_dias'] == 30


def test_stats_pacientes_por_status_respeita_periodo(client, login, edot):
    h = login('membro@t')
    _criar(client, h, edot)
    assert client.get('/stats/', headers=h).get_json()['pacientes_por_status'] == {'sedacao_continua': 1}
    assert client.get('/stats/?data_fim=2000-01-01', headers=h).get_json()['pacientes_por_status'] == {}
