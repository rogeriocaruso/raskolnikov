"""Pacientes: criação, validação, transições de status, arquivamento, histórico."""
import concurrent.futures as cf

import pytest

from conftest import novo_paciente, nova_ronda, uid

STATUS_VALIDOS = ['sedacao_continua', 'sedacao_pausada', 'acompanhamento', 'pausar_acompanhamento',
                  'protocolo_me', 'me_sem_confirmacao', 'me_confirmado', 'me_com_doacao', 'me_cim',
                  'me_naf', 'pcr_antes_doacao']
ARQUIVAVEIS = ['pausar_acompanhamento', 'me_sem_confirmacao', 'me_confirmado', 'me_com_doacao',
               'me_cim', 'me_naf', 'pcr_antes_doacao']


def base(mundo, **extra):
    d = dict(nome='QA-AB', prontuario='QA-P' + uid(), edot_id=mundo.edot_a1['id'], status='sedacao_continua')
    d.update(extra)
    return d


# ── Criação ──────────────────────────────────────────────────────────────────

def test_criar_paciente_completo(mundo):
    r = mundo.membro_a1.post('/patients/', json=base(
        mundo, nome='  QA-jd  ', prontuario=' qa-abc' + uid(), setor_id=mundo.setor_a1['id'],
        data_nascimento='1970-01-31', data_internacao='2026-12-01T10:30', causa_morte='AVC',
        observacoes='obs'))
    assert r.status_code == 201
    p = r.json()['paciente']
    assert p['nome'] == 'QA-jd' and p['prontuario'].startswith('QA-ABC')
    assert p['data_nascimento'] == '1970-01-31' and p['data_internacao'].startswith('2026-12-01T10:30')
    assert p['setor_nome'] == mundo.setor_a1['nome']
    h = mundo.membro_a1.get(f'/patients/{p["id"]}/historico').json()['historico']
    assert h[0]['campo_alterado'] == 'criacao' and h[0]['valor_novo'] == 'sedacao_continua'


def test_criar_paciente_sem_status_usa_default_valido(mundo):
    """Sem 'status' no corpo, o servidor usa o default 'potencial_doador', que não
    está em STATUS_PACIENTE → 400. Esperado: 201 com um status inicial válido."""
    d = base(mundo)
    del d['status']
    r = mundo.coord_a1.post('/patients/', json=d)
    assert r.status_code == 201, f'{r.status_code}: {r.text[:200]}'


@pytest.mark.parametrize('status', STATUS_VALIDOS)
def test_criar_com_cada_status_valido(mundo, status):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status=status)
    assert p['status'] == status


def test_criar_com_status_arquivado_rejeitado(mundo):
    """Criar paciente já com status 'arquivado' (mas arquivado=false) gera registro incoerente."""
    r = mundo.coord_a1.post('/patients/', json=base(mundo, status='arquivado'))
    assert r.status_code == 400, f'{r.status_code}: {r.text[:200]}'


@pytest.mark.parametrize('status', ['xyz', '', None, 123, 'POTENCIAL'])
def test_criar_status_invalido_400(mundo, status):
    r = mundo.coord_a1.post('/patients/', json=base(mundo, status=status))
    assert r.status_code == 400 or (status in ('', None) and r.status_code == 201), r.text


@pytest.mark.parametrize('faltando', ['nome', 'prontuario', 'edot_id'])
def test_criar_campos_obrigatorios(mundo, faltando):
    d = base(mundo)
    del d[faltando]
    assert mundo.coord_a1.post('/patients/', json=d).status_code == 400


@pytest.mark.parametrize('extra', [
    {'nome': 123},
    {'nome': ['A']},
    {'prontuario': 12345},
    {'prontuario': {'a': 1}},
    {'nome': 'N' * 201},
    {'prontuario': 'P' * 51},
    {'setor_id': 'abc'},
    {'setor_id': 999999999},
    {'data_nascimento': 19700101},
    {'causa_morte': {'x': 1}},
    {'observacoes': ['a', 'b']},
    {'edot_id': str},  # placeholder substituído abaixo
])
def test_criar_entradas_ruins_sem_500(mundo, extra):
    """Tipos/tamanhos inválidos devem retornar 4xx, nunca 500."""
    if extra.get('edot_id') is str:
        extra = {'edot_id': str(mundo.edot_a1['id'])}
    r = mundo.coord_a1.post('/patients/', json=base(mundo, **extra))
    assert r.status_code in (400, 403, 409, 422), f'{extra} → {r.status_code}: {r.text[:200]}'


def test_criar_edot_id_string_tratado(mundo):
    """edot_id enviado como string ('123') deveria ser aceito (ou 400), não 403 'Sem acesso'."""
    r = mundo.coord_a1.post('/patients/', json=base(mundo, edot_id=str(mundo.edot_a1['id'])))
    assert r.status_code in (201, 400), r.status_code


@pytest.mark.parametrize('corpo', ['[1,2]', '"texto"', '{"nome":', 'null'])
def test_criar_corpo_nao_objeto_sem_500(mundo, corpo):
    r = mundo.coord_a1.post('/patients/', data=corpo, headers={'Content-Type': 'application/json'})
    assert r.status_code == 400, f'{corpo} → {r.status_code}'


def test_data_invalida_rejeitada_e_nao_ignorada(mundo):
    """Data inválida é silenciosamente gravada como nula; esperado 400."""
    r = mundo.coord_a1.post('/patients/', json=base(mundo, data_nascimento='31/01/1970'))
    assert r.status_code == 400, f'aceitou data inválida: {r.json().get("paciente", {}).get("data_nascimento")}'


def test_data_nascimento_no_futuro_rejeitada(mundo):
    r = mundo.coord_a1.post('/patients/', json=base(mundo, data_nascimento='2999-01-01'))
    assert r.status_code == 400


def test_unicode_e_html_armazenados_literalmente(mundo):
    nome = 'QA-Ção <b>漢字</b> 🫀'
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], nome=nome)
    assert mundo.coord_a1.get(f'/patients/{p["id"]}').json()['paciente']['nome'] == nome


def test_duplicidade_409(mundo):
    d = base(mundo)
    assert mundo.coord_a1.post('/patients/', json=d).status_code == 201
    assert mundo.coord_a1.post('/patients/', json=d).status_code == 409
    d2 = dict(d, nome='QA-OUTRO')
    assert mundo.coord_a1.post('/patients/', json=d2).status_code == 409
    # mesmo prontuário em outra EDOT é permitido
    assert mundo.coord_b1.post('/patients/', json=dict(d, edot_id=mundo.edot_b1['id'])).status_code == 201


def test_duplicidade_concorrente_sem_500(mundo):
    """Duas criações simultâneas do mesmo paciente: uma 201 e outra 409 — nunca 500."""
    d = base(mundo)
    with cf.ThreadPoolExecutor(6) as ex:
        codes = list(ex.map(lambda _: mundo.coord_a1.post('/patients/', json=d).status_code, range(6)))
    assert codes.count(201) == 1 and 500 not in codes, codes


def test_recadastro_apos_arquivamento(mundo):
    """Paciente arquivado com o mesmo nome+prontuário impede novo cadastro (409)
    e não há endpoint de desarquivar — o caso fica bloqueado para sempre."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='me_cim')
    assert mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={}).status_code == 200
    r = mundo.coord_a1.post('/patients/', json=base(mundo, nome=p['nome'], prontuario=p['prontuario']))
    assert r.status_code == 201, f'{r.status_code}: {r.text[:200]}'


def test_endpoint_desarquivar_existe(mundo):
    """Não existe forma de desarquivar um paciente arquivado por engano."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='me_cim')
    mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={})
    codes = [mundo.coord_a1.post(f'/patients/{p["id"]}/desarquivar', json={}).status_code,
             mundo.admin.post(f'/patients/{p["id"]}/desarquivar', json={}).status_code]
    assert 200 in codes, f'nenhum endpoint de desarquivar: {codes}'


# ── Vínculo com ronda ───────────────────────────────────────────────────────

def test_paciente_em_ronda_aberta(mundo):
    r = nova_ronda(mundo.coord_a1, mundo.edot_a1['id'])
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], ronda_id=r['id'])
    assert p['ronda_id'] == r['id']


def test_paciente_em_ronda_encerrada_409(mundo):
    r = nova_ronda(mundo.coord_a1, mundo.edot_a1['id'])
    mundo.coord_a1.post(f'/rounds/{r["id"]}/encerrar', json={})
    resp = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], ronda_id=r['id'], esperado=409)
    assert 'encerrada' in resp.json()['erro']


@pytest.mark.parametrize('rid', ['1', 1.5, True, 999999999, -1])
def test_paciente_ronda_id_invalido_400(mundo, rid):
    novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], ronda_id=rid, esperado=400)


# ── Atualização / transições ─────────────────────────────────────────────────

def test_put_registra_historico_por_campo(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    r = mundo.membro_a1.put(f'/patients/{p["id"]}', json={'status': 'sedacao_pausada', 'observacoes': 'x',
                                                          'data_nascimento': '1980-05-05'})
    assert r.status_code == 200
    h = mundo.membro_a1.get(f'/patients/{p["id"]}/historico').json()['historico']
    campos = {x['campo_alterado'] for x in h}
    assert {'criacao', 'status', 'observacoes', 'data_nascimento'} <= campos
    # PUT idêntico não deve gerar histórico novo
    mundo.membro_a1.put(f'/patients/{p["id"]}', json={'status': 'sedacao_pausada', 'data_nascimento': '1980-05-05'})
    assert len(mundo.membro_a1.get(f'/patients/{p["id"]}/historico').json()['historico']) == len(h)


def test_fluxo_completo_ate_doacao_e_arquivo(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    for s in ['sedacao_pausada', 'protocolo_me', 'me_confirmado', 'me_com_doacao']:
        assert mundo.membro_a1.put(f'/patients/{p["id"]}', json={'status': s}).status_code == 200
    r = mundo.membro_a1.post(f'/patients/{p["id"]}/arquivar', json={'motivo': 'doação concluída'})
    assert r.status_code == 200
    d = mundo.membro_a1.get(f'/patients/{p["id"]}').json()['paciente']
    assert d['arquivado'] is True and d['status'] == 'arquivado'
    assert mundo.membro_a1.put(f'/patients/{p["id"]}', json={'observacoes': 'x'}).status_code == 409
    assert mundo.membro_a1.post(f'/patients/{p["id"]}/arquivar', json={}).status_code == 409
    ids = [x['id'] for x in mundo.membro_a1.get('/patients/?per_page=100').json()['pacientes']]
    assert p['id'] not in ids


def test_fluxo_pausar_acompanhamento(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='sedacao_pausada')
    for s in ['acompanhamento', 'pausar_acompanhamento']:
        assert mundo.coord_a1.put(f'/patients/{p["id"]}', json={'status': s}).status_code == 200
    assert mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={}).status_code == 200


@pytest.mark.parametrize('status', ARQUIVAVEIS)
def test_arquivar_status_arquivaveis(mundo, status):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status=status)
    assert mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={}).status_code == 200


@pytest.mark.parametrize('status', ['sedacao_continua', 'sedacao_pausada', 'acompanhamento', 'protocolo_me'])
def test_arquivar_status_nao_arquivavel_409(mundo, status):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status=status)
    assert mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={}).status_code == 409


def test_mensagem_erro_arquivar_lista_status_corretos(mundo):
    """A mensagem de erro do /arquivar deve citar os status realmente arquiváveis
    (inclui Acompanhamento Pausado, C.I.M., N.A.F., PCR), não a lista antiga."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='sedacao_continua')
    msg = mundo.coord_a1.post(f'/patients/{p["id"]}/arquivar', json={}).json()['erro']
    for termo in ('Acompanhamento Pausado', 'PCR'):
        assert termo in msg, msg
    assert 'M.E. Sem Doação' not in msg, msg


@pytest.mark.parametrize('perfil,esperado', [('admin', 403), ('opo_user_a', 403)])
def test_arquivar_por_perfil(mundo, perfil, esperado):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='me_cim')
    assert getattr(mundo, perfil).post(f'/patients/{p["id"]}/arquivar', json={}).status_code == esperado


def test_put_status_arquivado_bloqueado(mundo):
    """PUT com status='arquivado' contorna /arquivar: paciente fica com status
    'arquivado' mas arquivado=false, sem passar pela regra de status arquiváveis."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='sedacao_continua')
    r = mundo.coord_a1.put(f'/patients/{p["id"]}', json={'status': 'arquivado'})
    assert r.status_code in (400, 409), f'{r.status_code}: {r.json()}'


@pytest.mark.parametrize('de,para', [
    ('sedacao_continua', 'me_com_doacao'),
    ('me_com_doacao', 'sedacao_continua'),
    ('me_naf', 'me_com_doacao'),
    ('pcr_antes_doacao', 'protocolo_me'),
    ('sedacao_continua', 'me_confirmado'),
])
def test_transicao_invalida_rejeitada(mundo, de, para):
    """O servidor deveria validar a máquina de estados (a UI só oferece transições
    adjacentes); hoje aceita qualquer salto, distorcendo o funil de indicadores."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status=de)
    r = mundo.coord_a1.put(f'/patients/{p["id"]}', json={'status': para})
    assert r.status_code in (400, 409), f'{de}→{para} aceito'


@pytest.mark.parametrize('corpo', [
    {'nome': None}, {'nome': ''}, {'nome': 'N' * 300}, {'setor_id': 'abc'}, {'setor_id': 999999999},
    {'status': None}, {'status': 5}, {'data_internacao': 123}, {'nome': ['x']}, {'observacoes': {'a': 1}},
])
def test_put_entradas_ruins_sem_500(mundo, corpo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    r = mundo.coord_a1.put(f'/patients/{p["id"]}', json=corpo)
    assert r.status_code in (400, 409, 422), f'{corpo} → {r.status_code}: {r.text[:200]}'


def test_put_campos_imutaveis_ignorados(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    mundo.coord_a1.put(f'/patients/{p["id"]}', json={'edot_id': mundo.edot_b1['id'], 'arquivado': True,
                                                      'prontuario': 'MUDOU', 'created_by': 1, 'ronda_id': 1})
    d = mundo.coord_a1.get(f'/patients/{p["id"]}').json()['paciente']
    assert d['edot_id'] == mundo.edot_a1['id'] and d['arquivado'] is False and d['prontuario'] == p['prontuario']


def test_opo_pode_editar_paciente_da_sua_opo(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    assert mundo.opo_user_a.put(f'/patients/{p["id"]}', json={'observacoes': 'opo'}).status_code == 200


# ── Listagem ────────────────────────────────────────────────────────────────

def test_listagem_filtros(mundo):
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'], status='me_naf')
    c = mundo.coord_a1
    assert any(x['id'] == p['id'] for x in c.get(f'/patients/?search={p["prontuario"]}').json()['pacientes'])
    assert all(x['status'] == 'me_naf' for x in c.get('/patients/?status=me_naf').json()['pacientes'])
    assert c.get('/patients/?data_inicio=2999-01-01').json()['total'] == 0


@pytest.mark.parametrize('qs', ['page=abc', 'per_page=abc', 'page=-1', 'per_page=0', 'per_page=-5',
                                'per_page=100000', 'page=99999', 'data_inicio=lixo', 'dias=abc',
                                'search=%25%27%22', 'search=%00', 'status=%00', 'edot_id=abc'])
def test_listagem_parametros_estranhos_sem_500(mundo, qs):
    r = mundo.coord_a1.get(f'/patients/?{qs}')
    assert r.status_code in (200, 400), f'{qs} → {r.status_code}'


def test_listagem_per_page_limitado(mundo):
    r = mundo.admin.get('/patients/?per_page=100000')
    assert r.status_code == 200 and len(r.json()['pacientes']) <= 100
