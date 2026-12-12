"""Rondas: início, contagem sugerida, encerramento (novos/acompanhamento/legado),
correção, estados inválidos e validação."""
import concurrent.futures as cf

import pytest

from conftest import novo_paciente, nova_ronda, uid


def test_iniciar_ronda_defaults_e_geo(mundo):
    r = mundo.membro_a1.post('/rounds/', json={'geo_lat': -30.03, 'geo_lng': -51.2, 'geo_precisao': 12})
    assert r.status_code == 201
    d = r.json()['ronda']
    assert d['edot_id'] == mundo.edot_a1['id'] and d['turno'] == 'plantao' and d['data_fim'] is None
    assert d['geo_lat_inicio'] == -30.03


@pytest.mark.parametrize('turno', ['manha', 'tarde', 'noite', 'plantao'])
def test_turnos_validos(mundo, turno):
    assert nova_ronda(mundo.coord_a1, turno=turno)['turno'] == turno


@pytest.mark.parametrize('turno', ['madrugada', '', None, 1])
def test_turno_invalido_400(mundo, turno):
    assert mundo.coord_a1.post('/rounds/', json={'turno': turno}).status_code == 400


def test_admin_sem_edot_id_400(mundo):
    assert mundo.admin.post('/rounds/', json={}).status_code == 400


@pytest.mark.parametrize('corpo', [
    {'edot_id': 999999999}, {'edot_id': 'abc'}, {'edot_id': -1}, {'edot_id': [1]},
    {'setor_id': 'abc'}, {'geo_lat': 'abc'}, {'geo_lng': {'a': 1}}, {'geo_precisao': 'x'},
])
def test_iniciar_entradas_ruins_sem_500(mundo, corpo):
    """cet_admin iniciando ronda com dados inválidos: deve ser 4xx, não 500."""
    c = dict(edot_id=mundo.edot_a1['id'])
    c.update(corpo)
    r = mundo.admin.post('/rounds/', json=c)
    assert r.status_code in (400, 403, 404), f'{corpo} → {r.status_code}: {r.text[:200]}'


def test_geo_fora_do_intervalo_rejeitada(mundo):
    r = mundo.coord_a1.post('/rounds/', json={'geo_lat': 999, 'geo_lng': -999})
    assert r.status_code == 400, 'aceitou latitude 999 / longitude -999'


def test_contagem_sugerida_e_encerramento(edot_limpa):
    c = edot_limpa['coord']
    eid = edot_limpa['id']
    antigo1 = novo_paciente(c, eid)                      # acompanhamento
    antigo2 = novo_paciente(c, eid, status='me_cim')     # será arquivado → não conta
    c.post(f'/patients/{antigo2["id"]}/arquivar', json={})
    r = nova_ronda(c, eid)
    novo_paciente(c, eid, ronda_id=r['id'])
    novo_paciente(c, eid, ronda_id=r['id'])
    det = c.get(f'/rounds/{r["id"]}').json()
    assert det['contagem_sugerida'] == {'novos': 2, 'acompanhamento': 1}
    assert len(det['pacientes_edot']) == 3
    enc = c.post(f'/rounds/{r["id"]}/encerrar', json={'leitos_visitados': 10}).json()['ronda']
    assert (enc['potenciais_novos'], enc['potenciais_acompanhamento'], enc['potenciais_encontrados']) == (2, 1, 3)
    assert enc['data_fim'] and enc['leitos_visitados'] == 10


def test_encerrar_valores_editados(edot_limpa):
    c = edot_limpa['coord']
    r = nova_ronda(c, edot_limpa['id'])
    enc = c.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_novos': 4, 'potenciais_acompanhamento': '3',
                                                      'observacoes': 'fim'}).json()['ronda']
    assert (enc['potenciais_novos'], enc['potenciais_acompanhamento'], enc['potenciais_encontrados']) == (4, 3, 7)
    assert enc['observacoes'] == 'fim'


def test_encerrar_so_um_campo_editado(edot_limpa):
    c = edot_limpa['coord']
    novo_paciente(c, edot_limpa['id'])
    r = nova_ronda(c, edot_limpa['id'])
    enc = c.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_novos': 5}).json()['ronda']
    assert (enc['potenciais_novos'], enc['potenciais_acompanhamento'], enc['potenciais_encontrados']) == (5, 1, 6)


def test_encerrar_payload_legado(edot_limpa):
    c = edot_limpa['coord']
    r = nova_ronda(c, edot_limpa['id'])
    enc = c.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_encontrados': 9}).json()['ronda']
    assert enc['potenciais_encontrados'] == 9 and enc['potenciais_novos'] is None


@pytest.mark.parametrize('corpo', [
    {'potenciais_novos': -1}, {'potenciais_novos': 1.5}, {'potenciais_novos': 'x'},
    {'potenciais_novos': True}, {'potenciais_acompanhamento': None}, {'potenciais_encontrados': -3},
    {'potenciais_encontrados': 'abc'},
])
def test_encerrar_contagem_invalida_400(mundo, corpo):
    r = nova_ronda(mundo.coord_a1)
    assert mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json=corpo).status_code == 400
    # ronda continua aberta
    assert mundo.coord_a1.get(f'/rounds/{r["id"]}').json()['ronda']['data_fim'] is None


@pytest.mark.parametrize('corpo', [
    {'potenciais_novos': 10 ** 12},
    {'potenciais_encontrados': 10 ** 12},
    {'leitos_visitados': 'muitos'},
    {'leitos_visitados': -5},
    {'leitos_visitados': 10 ** 12},
    {'geo_lat': 'x'},
    {'observacoes': {'a': 1}},
])
def test_encerrar_entradas_ruins_sem_500(mundo, corpo):
    """Valores fora do tipo/intervalo no encerramento devem ser 400, nunca 500,
    e leitos negativos não deveriam ser aceitos."""
    r = nova_ronda(mundo.coord_a1)
    resp = mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json=corpo)
    assert resp.status_code == 400, f'{corpo} → {resp.status_code}: {resp.text[:200]}'


def test_encerrar_duas_vezes_409(mundo):
    r = nova_ronda(mundo.coord_a1)
    assert mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={}).status_code == 200
    assert mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={}).status_code == 409


def test_encerrar_concorrente_apenas_um_sucesso(mundo):
    """Dois encerramentos simultâneos: só um deveria ter sucesso (o outro 409)."""
    resultados = []
    for _ in range(5):
        r = nova_ronda(mundo.coord_a1)
        with cf.ThreadPoolExecutor(2) as ex:
            codes = sorted(ex.map(lambda v: mundo.coord_a1.post(
                f'/rounds/{r["id"]}/encerrar', json={'potenciais_novos': v, 'potenciais_acompanhamento': 0}
            ).status_code, [1, 2]))
        resultados.append(codes)
    assert all(c == [200, 409] for c in resultados), resultados


def test_opo_pode_encerrar_ronda_da_sua_opo(mundo):
    """Documenta o comportamento atual: OPO (somente leitura em outros pontos) consegue
    encerrar ronda aberta de uma EDOT, apesar de não poder iniciá-la."""
    r = nova_ronda(mundo.coord_a1)
    resp = mundo.opo_user_a.post(f'/rounds/{r["id"]}/encerrar', json={})
    assert resp.status_code == 403, f'OPO encerrou ronda: {resp.status_code}'


def test_multiplas_rondas_abertas_mesmo_usuario(mundo, fresh_user):
    """Um mesmo usuário consegue ter várias rondas abertas simultaneamente na mesma EDOT."""
    u = fresh_user()
    nova_ronda(u)
    r = u.post('/rounds/', json={})
    assert r.status_code == 409, 'segunda ronda aberta permitida para o mesmo usuário'


# ── Correção (PUT) ──────────────────────────────────────────────────────────

def test_corrigir_ronda_recalcula_total(mundo):
    r = nova_ronda(mundo.coord_a1)
    mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_novos': 1, 'potenciais_acompanhamento': 1})
    d = mundo.opo_user_a.put(f'/rounds/{r["id"]}', json={'potenciais_novos': 5}).json()['ronda']
    assert d['potenciais_encontrados'] == 6


def test_corrigir_total_inconsistente_rejeitado(mundo):
    """PUT com potenciais_encontrados divergente de novos+acompanhamento é aceito com 200
    mas o valor é descartado silenciosamente. Esperado: 400 ou aplicar o valor."""
    r = nova_ronda(mundo.coord_a1)
    mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_novos': 1, 'potenciais_acompanhamento': 2})
    resp = mundo.admin.put(f'/rounds/{r["id"]}', json={'potenciais_encontrados': 10})
    assert resp.status_code == 400 or resp.json()['ronda']['potenciais_encontrados'] == 10, resp.json()


def test_corrigir_ronda_legado_parcial_mantem_coerencia(mundo):
    """Ronda legada (só total=9). Corrigir só potenciais_novos=2 deixa total=9,
    novos=2 e acompanhamento=None — incoerente."""
    r = nova_ronda(mundo.coord_a1)
    mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={'potenciais_encontrados': 9})
    d = mundo.admin.put(f'/rounds/{r["id"]}', json={'potenciais_novos': 2}).json()['ronda']
    assert d['potenciais_acompanhamento'] is not None and \
        d['potenciais_encontrados'] == d['potenciais_novos'] + d['potenciais_acompanhamento'], d


@pytest.mark.parametrize('corpo', [
    {'turno': 'madrugada'}, {'turno': 'x' * 50}, {'turno': None},
    {'potenciais_encontrados': -5}, {'potenciais_encontrados': 'abc'},
    {'leitos_visitados': 'abc'}, {'leitos_visitados': -1},
])
def test_corrigir_entradas_ruins_400(mundo, corpo):
    """PUT /rounds não valida turno, total e leitos: aceita valores inválidos ou dá 500."""
    r = nova_ronda(mundo.coord_a1)
    mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={})
    resp = mundo.admin.put(f'/rounds/{r["id"]}', json=corpo)
    assert resp.status_code == 400, f'{corpo} → {resp.status_code}: {resp.text[:200]}'


def test_corrigir_ronda_aberta_bloqueado(mundo):
    """Docstring do endpoint: 'Corrige campos de uma ronda encerrada'. Ronda aberta não deveria ser corrigida."""
    r = nova_ronda(mundo.coord_a1)
    resp = mundo.admin.put(f'/rounds/{r["id"]}', json={'potenciais_novos': 3, 'potenciais_acompanhamento': 3})
    assert resp.status_code in (400, 409)


# ── Listagem ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('qs', ['page=abc', 'per_page=0', 'per_page=-1', 'data_inicio=x', 'dias=abc',
                                'data_fim=2020-13-45', 'opo_id=abc'])
def test_listar_rondas_parametros_estranhos(mundo, qs):
    assert mundo.admin.get(f'/rounds/?{qs}').status_code in (200, 400)


def test_listar_rondas_filtro_periodo(mundo):
    r = nova_ronda(mundo.coord_a1)
    ids = lambda qs: [x['id'] for x in mundo.coord_a1.get(f'/rounds/?per_page=100&{qs}').json()['rondas']]
    assert r['id'] in ids('dias=1')
    assert r['id'] not in ids('data_fim=2000-01-01')
