"""Entrevistas familiares (doação de tecidos em PCR / BTOH)."""
import pytest

from conftest import nova_entrevista, uid


def base(mundo, **extra):
    d = dict(iniciais='qa', prontuario='QA-E' + uid(), edot_id=mundo.edot_a1['id'],
             resultado='naf', idade=40, diagnostico='QA-diag', local_obito='UTI',
             data_obito='2026-12-01T10:00', data_entrevista='2026-12-01T12:00', tecidos='corneas')
    d.update(extra)
    return d


def test_criar_entrevista_autorizacao(mundo):
    r = mundo.membro_a1.post('/entrevistas/', json=base(mundo, resultado='autorizacao'))
    assert r.status_code == 201
    e = r.json()['entrevista']
    assert e['iniciais'] == 'QA' and e['resultado'] == 'autorizacao' and e['tecidos'] == 'corneas'
    assert e['data_obito'].startswith('2026-12-01T10:00') and e['criador_nome']


def test_criar_cim_absoluta(mundo):
    r = mundo.coord_a1.post('/entrevistas/', json=base(mundo, cim_absoluta=True, cim_motivo='HIV'))
    e = r.json()['entrevista']
    assert r.status_code == 201 and e['resultado'] == 'cim' and e['tecidos'] is None and e['data_entrevista'] is None


def test_cim_absoluta_sem_motivo_400(mundo):
    assert mundo.coord_a1.post('/entrevistas/', json=base(mundo, cim_absoluta=True)).status_code == 400


@pytest.mark.parametrize('resultado', ['cim', 'xyz', None, ''])
def test_resultado_invalido_sem_cim_400(mundo, resultado):
    assert mundo.coord_a1.post('/entrevistas/', json=base(mundo, resultado=resultado)).status_code == 400


@pytest.mark.parametrize('faltando', ['iniciais', 'prontuario', 'edot_id'])
def test_obrigatorios(mundo, faltando):
    d = base(mundo)
    del d[faltando]
    assert mundo.coord_a1.post('/entrevistas/', json=d).status_code == 400


@pytest.mark.parametrize('extra', [
    {'tecidos': None}, {'diagnostico': None}, {'local_obito': None}, {'observacoes': None},
    {'idade': 'abc'}, {'idade': -5}, {'idade': 10 ** 12}, {'iniciais': 'X' * 30},
    {'prontuario': 'P' * 60}, {'diagnostico': 'D' * 300}, {'iniciais': 123},
    {'data_obito': 20261201}, {'cim_absoluta': True, 'cim_motivo': 123},
])
def test_criar_entradas_ruins_sem_500(mundo, extra):
    """Campos null/tipos errados/tamanhos excessivos → 400 (ou 201 se o valor é aceitável),
    nunca 500. Ex.: 'tecidos': null quebra em .strip()."""
    r = mundo.coord_a1.post('/entrevistas/', json=base(mundo, **extra))
    assert r.status_code in (201, 400), f'{extra} → {r.status_code}: {r.text[:150]}'
    if r.status_code == 201 and 'idade' in extra:
        pytest.fail(f'idade inválida aceita: {extra}')


@pytest.mark.parametrize('corpo,ctype', [('{"x":', 'application/json'), ('[1]', 'application/json'),
                                         ('a=b', 'application/x-www-form-urlencoded')])
def test_criar_corpo_invalido_400(mundo, corpo, ctype):
    r = mundo.coord_a1.post('/entrevistas/', data=corpo, headers={'Content-Type': ctype})
    assert r.status_code in (400, 415), f'{corpo} → {r.status_code}'


def test_data_entrevista_anterior_ao_obito_rejeitada(mundo):
    r = mundo.coord_a1.post('/entrevistas/', json=base(mundo, data_obito='2026-12-02T10:00',
                                                       data_entrevista='2026-12-01T10:00'))
    assert r.status_code == 400


def test_atualizar_e_arquivar(mundo):
    e = nova_entrevista(mundo.coord_a1, mundo.edot_a1['id'])
    r = mundo.membro_a1.put(f'/entrevistas/{e["id"]}', json={'resultado': 'naf', 'observacoes': ' obs '})
    assert r.status_code == 200 and r.json()['entrevista']['observacoes'] == 'obs'
    r = mundo.membro_a1.put(f'/entrevistas/{e["id"]}', json={'cim_absoluta': True, 'cim_motivo': 'sepse'})
    assert r.json()['entrevista']['resultado'] == 'cim'
    r = mundo.membro_a1.put(f'/entrevistas/{e["id"]}', json={'cim_absoluta': False, 'resultado': 'autorizacao'})
    assert r.json()['entrevista']['resultado'] == 'autorizacao' and r.json()['entrevista']['cim_motivo'] is None
    assert mundo.membro_a1.post(f'/entrevistas/{e["id"]}/arquivar').status_code == 200
    assert mundo.membro_a1.post(f'/entrevistas/{e["id"]}/arquivar').status_code == 409
    assert mundo.membro_a1.put(f'/entrevistas/{e["id"]}', json={'observacoes': 'x'}).status_code == 409
    arq = mundo.membro_a1.get('/entrevistas/?arquivado=true&per_page=100').json()['entrevistas']
    assert any(x['id'] == e['id'] for x in arq)


def test_put_resultado_cim_sem_cim_absoluta_incoerente(mundo):
    """PUT {'resultado':'cim'} (sem cim_absoluta) grava resultado=cim com cim_absoluta=false
    e sem motivo — estado que o POST não permite criar."""
    e = nova_entrevista(mundo.coord_a1, mundo.edot_a1['id'])
    r = mundo.coord_a1.put(f'/entrevistas/{e["id"]}', json={'resultado': 'cim'})
    assert r.status_code == 400, r.json()


@pytest.mark.parametrize('corpo', [{'iniciais': ''}, {'iniciais': None}, {'prontuario': ''},
                                   {'idade': 'abc'}, {'iniciais': 'X' * 30}, {'data_obito': 5}])
def test_put_entradas_ruins_sem_500(mundo, corpo):
    """Apagar campo obrigatório (iniciais/prontuário) ou tipo errado → 400, nunca 500."""
    e = nova_entrevista(mundo.coord_a1, mundo.edot_a1['id'])
    r = mundo.coord_a1.put(f'/entrevistas/{e["id"]}', json=corpo)
    assert r.status_code == 400, f'{corpo} → {r.status_code}: {r.text[:150]}'


@pytest.mark.parametrize('qs', ['page=abc', 'per_page=abc', 'per_page=0', 'page=-1', 'arquivado=talvez',
                                'resultado=%27', 'data_inicio=x'])
def test_listar_parametros_estranhos_sem_500(mundo, qs):
    r = mundo.coord_a1.get(f'/entrevistas/?{qs}')
    assert r.status_code in (200, 400), f'{qs} → {r.status_code}'


@pytest.mark.parametrize('qs', ['dias=abc', 'dias=', 'dias=1.5'])
def test_stats_entrevistas_parametro_invalido_sem_500(mundo, qs):
    r = mundo.coord_a1.get(f'/entrevistas/stats?{qs}')
    assert r.status_code in (200, 400), f'{qs} → {r.status_code}'


def test_stats_entrevistas_escopo(mundo):
    c = mundo.coord_a2.get('/entrevistas/stats?dias=3650').json()
    antes = c['total']
    nova_entrevista(mundo.coord_a2, mundo.edot_a2['id'], resultado='autorizacao')
    nova_entrevista(mundo.coord_a1, mundo.edot_a1['id'])
    d = mundo.coord_a2.get('/entrevistas/stats?dias=3650').json()
    assert d['total'] == antes + 1
