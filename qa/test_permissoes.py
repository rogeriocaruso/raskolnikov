"""Matriz endpoint × perfil e isolamento entre OPOs/EDOTs (IDOR)."""
import pytest

from conftest import novo_paciente, nova_ronda, nova_entrevista, uid

PERFIS = ['admin', 'opo_user_a', 'opo_user_b', 'coord_a1', 'membro_a1', 'coord_a2',
          'coord_b1', 'membro_b1']


def cli(mundo, nome):
    return getattr(mundo, nome)


@pytest.fixture(scope='module')
def dados_a1(mundo):
    """Paciente, ronda e entrevista na EDOT A1 (OPO A)."""
    p = novo_paciente(mundo.coord_a1, mundo.edot_a1['id'])
    r = nova_ronda(mundo.coord_a1, mundo.edot_a1['id'])
    e = nova_entrevista(mundo.coord_a1, mundo.edot_a1['id'])
    return dict(paciente=p, ronda=r, entrevista=e)


# ── Leitura de recurso individual ────────────────────────────────────────────
# quem enxerga A1: admin, OPO A, usuários da A1
PODE_LER_A1 = {'admin', 'opo_user_a', 'coord_a1', 'membro_a1'}


@pytest.mark.parametrize('perfil', PERFIS)
@pytest.mark.parametrize('rota', ['/patients/{paciente}', '/patients/{paciente}/historico',
                                  '/rounds/{ronda}', '/entrevistas/{entrevista}'])
def test_leitura_individual_isolada(mundo, dados_a1, perfil, rota):
    url = rota.format(**{k: v['id'] for k, v in dados_a1.items()})
    r = cli(mundo, perfil).get(url)
    esperado = 200 if perfil in PODE_LER_A1 else 403
    assert r.status_code == esperado, f'{perfil} {url}: {r.status_code}'


# ── Listagens não vazam outras EDOTs ─────────────────────────────────────────
@pytest.mark.parametrize('perfil', ['opo_user_b', 'coord_a2', 'coord_b1', 'membro_b1'])
@pytest.mark.parametrize('lista,chave', [('/patients/?per_page=100', 'pacientes'),
                                         ('/rounds/?per_page=100', 'rondas'),
                                         ('/entrevistas/?per_page=100', 'entrevistas')])
def test_listagens_nao_vazam(mundo, dados_a1, perfil, lista, chave):
    c = cli(mundo, perfil)
    for extra in ('', f'&edot_id={mundo.edot_a1["id"]}', f'&opo_id={mundo.opo_a["id"]}'):
        itens = c.get(lista + extra).json()[chave]
        assert all(i['edot_id'] != mundo.edot_a1['id'] for i in itens), (perfil, extra)


@pytest.mark.parametrize('perfil', ['coord_a2', 'coord_b1', 'membro_b1', 'opo_user_b'])
def test_stats_nao_vazam_outra_edot(mundo, dados_a1, perfil):
    r = cli(mundo, perfil).get(f'/stats/?edot_id={mundo.edot_a1["id"]}')
    assert r.status_code == 200
    # recalcula: o próprio escopo do perfil — nunca deve "ver" o paciente da A1
    for rel in ('pacientes', 'rondas', 'tecidos'):
        rr = cli(mundo, perfil).get(f'/reports/{rel}.csv?edot_id={mundo.edot_a1["id"]}')
        assert rr.status_code == 200
        assert mundo.edot_a1['hospital_nome'] not in rr.text, (perfil, rel)


# ── Escrita cruzada ──────────────────────────────────────────────────────────
@pytest.mark.parametrize('perfil', ['opo_user_b', 'coord_a2', 'coord_b1', 'membro_b1'])
def test_escrita_cruzada_negada(mundo, dados_a1, perfil):
    c = cli(mundo, perfil)
    pid, rid, eid = (dados_a1[k]['id'] for k in ('paciente', 'ronda', 'entrevista'))
    assert c.put(f'/patients/{pid}', json={'observacoes': 'x'}).status_code == 403
    assert c.post(f'/patients/{pid}/arquivar', json={}).status_code == 403
    assert c.post(f'/rounds/{rid}/encerrar', json={}).status_code == 403
    assert c.put(f'/rounds/{rid}', json={'observacoes': 'x'}).status_code == 403
    assert c.put(f'/entrevistas/{eid}', json={'observacoes': 'x'}).status_code == 403
    assert c.post(f'/entrevistas/{eid}/arquivar').status_code == 403


@pytest.mark.parametrize('perfil', ['coord_a2', 'coord_b1', 'membro_b1'])
def test_criar_em_outra_edot_negado(mundo, perfil):
    c = cli(mundo, perfil)
    a1 = mundo.edot_a1['id']
    assert c.post('/patients/', json={'nome': 'QA-X', 'prontuario': 'QA-X' + uid(), 'edot_id': a1,
                                      'status': 'sedacao_continua'}).status_code == 403
    assert c.post('/rounds/', json={'edot_id': a1}).status_code == 403
    assert c.post('/entrevistas/', json={'iniciais': 'QA', 'prontuario': 'QA-X', 'edot_id': a1,
                                         'resultado': 'naf'}).status_code == 403


def test_paciente_em_ronda_de_outra_edot_negado(mundo):
    r_b1 = nova_ronda(mundo.coord_b1, mundo.edot_b1['id'])
    r = mundo.coord_a1.post('/patients/', json={
        'nome': 'QA-X', 'prontuario': 'QA-X' + uid(), 'edot_id': mundo.edot_a1['id'],
        'status': 'sedacao_continua', 'ronda_id': r_b1['id']})
    assert r.status_code == 400


# ── Regras por perfil ────────────────────────────────────────────────────────
@pytest.mark.parametrize('perfil,esperado', [('admin', 403), ('opo_user_a', 403),
                                             ('coord_a1', 201), ('membro_a1', 201)])
def test_criar_paciente_por_perfil(mundo, perfil, esperado):
    r = cli(mundo, perfil).post('/patients/', json={
        'nome': 'QA-PP', 'prontuario': 'QA-PP' + uid(), 'edot_id': mundo.edot_a1['id'],
        'status': 'sedacao_continua'})
    assert r.status_code == esperado


@pytest.mark.parametrize('perfil,esperado', [('admin', 201), ('opo_user_a', 403),
                                             ('coord_a1', 201), ('membro_a1', 201)])
def test_iniciar_ronda_por_perfil(mundo, perfil, esperado):
    r = cli(mundo, perfil).post('/rounds/', json={'edot_id': mundo.edot_a1['id']})
    assert r.status_code == esperado


@pytest.mark.parametrize('perfil,esperado', [('admin', 200), ('opo_user_a', 200),
                                             ('coord_a1', 403), ('membro_a1', 403)])
def test_corrigir_ronda_por_perfil(mundo, perfil, esperado):
    # Correção vale só para ronda encerrada (ver test_corrigir_ronda_aberta_bloqueado)
    ronda = nova_ronda(mundo.coord_a1, mundo.edot_a1['id'])
    assert mundo.coord_a1.post(f'/rounds/{ronda["id"]}/encerrar', json={}).status_code == 200
    r = cli(mundo, perfil).put(f'/rounds/{ronda["id"]}', json={'observacoes': 'c'})
    assert r.status_code == esperado


@pytest.mark.parametrize('perfil,esperado', [('admin', 403), ('opo_user_a', 403),
                                             ('coord_a1', 201), ('membro_a1', 201)])
def test_criar_entrevista_por_perfil(mundo, perfil, esperado):
    r = cli(mundo, perfil).post('/entrevistas/', json={
        'iniciais': 'QA', 'prontuario': 'QA-E' + uid(), 'edot_id': mundo.edot_a1['id'],
        'resultado': 'naf'})
    assert r.status_code == esperado


@pytest.mark.parametrize('perfil,esperado', [('admin', 200), ('opo_user_a', 200),
                                             ('coord_a1', 403), ('membro_a1', 403)])
def test_stats_edots_por_perfil(mundo, perfil, esperado):
    assert cli(mundo, perfil).get('/stats/edots').status_code == esperado


def test_stats_edots_opo_escopo(mundo):
    ids = {e['edot']['id'] for e in mundo.opo_user_a.get('/stats/edots').json()['edots']}
    assert mundo.edot_a1['id'] in ids and mundo.edot_b1['id'] not in ids


@pytest.mark.parametrize('perfil,esperado', [('admin', 200), ('opo_user_a', 200),
                                             ('coord_a1', 403), ('membro_a1', 403)])
def test_listar_opos_por_perfil(mundo, perfil, esperado):
    assert cli(mundo, perfil).get('/admin/opos').status_code == esperado


@pytest.mark.parametrize('perfil,esperado', [('admin', 200), ('opo_user_a', 200),
                                             ('coord_a1', 200), ('membro_a1', 403)])
def test_listar_usuarios_por_perfil(mundo, perfil, esperado):
    assert cli(mundo, perfil).get('/admin/usuarios').status_code == esperado


def test_listar_usuarios_escopo(mundo):
    emails_opo_a = {u['email'] for u in mundo.opo_user_a.get('/admin/usuarios').json()['usuarios']}
    emails_coord = {u['email'] for u in mundo.coord_a1.get('/admin/usuarios').json()['usuarios']}
    assert mundo.senhas['coordb1'][0] not in emails_opo_a
    assert mundo.senhas['coordb1'][0] not in emails_coord
    assert mundo.senhas['coorda2'][0] not in emails_coord
    

def test_listar_edots_escopo(mundo):
    ids = lambda c: {e['id'] for e in c.get('/admin/edots').json()['edots']}
    assert mundo.edot_b1['id'] not in ids(mundo.opo_user_a)
    assert ids(mundo.coord_a1) == {mundo.edot_a1['id']}


def test_setores_de_outra_edot_nao_listados(mundo):
    """edot_membro da B1 não deveria listar setores da A1 passando ?edot_id=."""
    r = mundo.membro_b1.get(f'/admin/setores?edot_id={mundo.edot_a1["id"]}')
    assert r.status_code == 403 or r.json()['setores'] == []


def test_coord_nao_cria_setor_em_outra_edot(mundo):
    """edot_coord da A2 não deveria criar setor na EDOT A1 (nem na B1, de outra OPO)."""
    r = mundo.coord_a2.post('/admin/setores', json={'nome': 'Setor intruso', 'edot_id': mundo.edot_b1['id']})
    assert r.status_code == 403, f'{r.status_code}: {r.text[:200]}'


def test_paciente_com_setor_de_outra_edot(mundo):
    """setor_id do paciente deveria pertencer à mesma EDOT."""
    r = mundo.coord_a1.post('/patients/', json={
        'nome': 'QA-ST', 'prontuario': 'QA-ST' + uid(), 'edot_id': mundo.edot_a1['id'],
        'status': 'sedacao_continua', 'setor_id': mundo.setor_b1['id']})
    assert r.status_code == 400, f'aceitou setor da EDOT B1: {r.status_code}'


def test_ronda_com_setor_de_outra_edot(mundo):
    r = mundo.coord_a1.post('/rounds/', json={'edot_id': mundo.edot_a1['id'],
                                              'setor_id': mundo.setor_b1['id']})
    assert r.status_code == 400, f'aceitou setor da EDOT B1: {r.status_code}'


def test_ids_inexistentes_404(mundo):
    c = mundo.admin
    for url in ('/patients/999999999', '/patients/999999999/historico', '/rounds/999999999',
                '/entrevistas/999999999'):
        assert c.get(url).status_code == 404, url
    assert c.put('/rounds/999999999', json={}).status_code == 404
    assert c.post('/rounds/999999999/encerrar', json={}).status_code == 404
    assert c.put('/admin/usuarios/999999999', json={}).status_code == 404
    assert mundo.coord_a1.put('/patients/999999999', json={}).status_code == 404
