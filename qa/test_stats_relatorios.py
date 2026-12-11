"""Stats do dashboard e relatórios (CSV/XLSX/PDF): consistência dos números,
filtros, escopo e robustez com conteúdo hostil."""
import io
import zipfile

import pytest

from conftest import novo_paciente, nova_ronda, nova_entrevista, uid

RELS = ['pacientes', 'rondas', 'tecidos', 'dashboard']
FMTS = ['csv', 'xlsx', 'pdf']


@pytest.fixture
def cenario(edot_limpa, mundo):
    """EDOT vazia com dados conhecidos."""
    c, eid = edot_limpa['coord'], edot_limpa['id']
    p_doacao = novo_paciente(c, eid, status='protocolo_me')
    for s in ('me_confirmado', 'me_com_doacao'):
        c.put(f'/patients/{p_doacao["id"]}', json={'status': s})
    novo_paciente(c, eid, status='me_naf')
    novo_paciente(c, eid, status='pcr_antes_doacao')
    p_cim = novo_paciente(c, eid, status='me_cim')
    c.post(f'/patients/{p_cim["id"]}/arquivar', json={})
    novo_paciente(c, eid, status='sedacao_continua')
    r1 = nova_ronda(c, eid)
    c.post(f'/rounds/{r1["id"]}/encerrar', json={'leitos_visitados': 7})
    r2 = nova_ronda(c, eid)
    c.post(f'/rounds/{r2["id"]}/encerrar', json={'leitos_visitados': 5})
    nova_entrevista(c, eid, resultado='autorizacao')
    nova_entrevista(c, eid, resultado='naf')
    nova_entrevista(c, eid, cim_absoluta=True, cim_motivo='QA', resultado=None)
    return edot_limpa


def test_stats_numeros_consistentes(cenario, mundo):
    for cli, qs in ((cenario['coord'], ''), (mundo.admin, f'edot_id={cenario["id"]}'),
                    (mundo.opo_user_a, f'edot_id={cenario["id"]}')):
        d = cli.get(f'/stats/?{qs}').json()
        assert d['possiveis_doadores'] == 5
        assert d['notificacoes_me'] == 4
        assert (d['me_com_doacao'], d['total_naf'], d['total_pcr'], d['total_cim']) == (1, 1, 1, 1)
        assert d['taxa_efetivacao'] == 25.0 and d['nao_efetivados_me'] == 3
        assert (d['total_entrevistas'], d['autorizacoes_btoh'], d['nao_efetivados_tecidos']) == (3, 1, 2)
        assert d['taxa_btoh'] == 33.3
        assert d['rondas_no_periodo'] == 2 and d['total_leitos_visitados'] == 12
        assert d['pacientes_por_status'] == {'me_com_doacao': 1, 'me_naf': 1, 'pcr_antes_doacao': 1,
                                             'sedacao_continua': 1}


def test_stats_periodo_futuro_zera(cenario):
    d = cenario['coord'].get('/stats/?data_inicio=2999-01-01').json()
    assert d['possiveis_doadores'] == 0 and d['rondas_no_periodo'] == 0 and d['total_entrevistas'] == 0


def test_stats_periodo_passado_zera_tudo(cenario):
    """Com data_fim no passado, todos os indicadores do período (inclusive
    pacientes_por_status) deveriam zerar; hoje pacientes_por_status ignora o período."""
    d = cenario['coord'].get('/stats/?data_fim=2000-01-01').json()
    assert d['possiveis_doadores'] == 0
    assert d['pacientes_por_status'] == {}, d['pacientes_por_status']


def test_stats_edots_bate_com_dados(cenario, mundo):
    linha = [e for e in mundo.admin.get('/stats/edots').json()['edots'] if e['edot']['id'] == cenario['id']][0]
    assert linha['pacientes_ativos'] == 4 and linha['doadores_confirmados'] == 1
    assert linha['total_rondas'] == 2 and linha['total_leitos'] == 12


@pytest.mark.parametrize('qs', ['dias=abc', 'dias=-5', 'dias=0', 'data_inicio=2026-02-30', 'data_fim=xx',
                                'opo_id=abc', 'edot_id=-1', 'dias=99999999'])
def test_stats_parametros_estranhos_sem_500(mundo, qs):
    r = mundo.admin.get(f'/stats/?{qs}')
    assert r.status_code in (200, 400), f'{qs} → {r.status_code}'


def test_stats_filtro_opo_admin(mundo, cenario):
    a = mundo.admin.get(f'/stats/?opo_id={mundo.opo_b["id"]}&edot_id={cenario["id"]}').json()
    assert a['possiveis_doadores'] == 0  # EDOT da OPO A filtrada por OPO B → vazio


# ── Relatórios ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('rel', RELS)
@pytest.mark.parametrize('fmt', FMTS)
def test_relatorio_formatos(cenario, rel, fmt):
    r = cenario['coord'].get(f'/reports/{rel}.{fmt}')
    assert r.status_code == 200, r.text[:200]
    assert f'filename="relatorio_{rel}.{fmt}"' in r.headers['Content-Disposition']
    if fmt == 'pdf':
        assert r.content[:4] == b'%PDF'
    elif fmt == 'xlsx':
        zipfile.ZipFile(io.BytesIO(r.content))
    else:
        assert r.content.startswith('﻿'.encode())


@pytest.mark.parametrize('fmt', ['doc', 'json', 'CSV', 'csv%00'])
def test_relatorio_formato_invalido(mundo, fmt):
    assert mundo.coord_a1.get(f'/reports/pacientes.{fmt}').status_code in (400, 404)


def test_relatorio_csv_conteudo(cenario):
    t = cenario['coord'].get('/reports/pacientes.csv').text
    assert t.count('\n') == 6  # cabeçalho + 5 pacientes (inclui arquivado)
    assert cenario['hospital_nome'] in t
    t = cenario['coord'].get('/reports/dashboard.csv').text
    assert 'Possíveis Doadores;5' in t and 'Leitos Visitados;12' in t


def test_relatorio_dashboard_bate_com_stats(cenario):
    """Sem filtros, /stats conta rondas dos últimos 30 dias e o relatório conta todas;
    ambos deveriam usar o mesmo período — aqui ambos devem dar 2."""
    t = cenario['coord'].get('/reports/dashboard.csv').text
    assert 'Rondas Realizadas;2' in t


@pytest.mark.parametrize('fmt', FMTS)
@pytest.mark.parametrize('conteudo', ['QA-<b>negrito', 'QA-a < b & c > d', 'QA-<script>x</script>',
                                      'QA-\x01\x02ctrl', 'QA-=1+1', '<para>'])
def test_relatorio_rondas_conteudo_hostil_sem_500(mundo, edot_limpa, fmt, conteudo):
    """Observações de ronda com '<', '&' ou caracteres de controle não podem
    derrubar a geração do relatório (500)."""
    c = edot_limpa['coord']
    r = nova_ronda(c, edot_limpa['id'], observacoes=conteudo)
    c.post(f'/rounds/{r["id"]}/encerrar', json={})
    resp = c.get(f'/reports/rondas.{fmt}')
    assert resp.status_code == 200, f'{conteudo!r} → {resp.status_code}'


@pytest.mark.parametrize('fmt', ['pdf', 'xlsx'])
def test_relatorio_pacientes_nome_com_menor_que(mundo, edot_limpa, fmt):
    novo_paciente(edot_limpa['coord'], edot_limpa['id'], nome='QA-<A')
    assert edot_limpa['coord'].get(f'/reports/pacientes.{fmt}').status_code == 200


def test_relatorio_xlsx_sem_formula_injection(mundo, edot_limpa):
    """Texto do usuário começando com '=' vira FÓRMULA no XLSX (openpyxl)."""
    c = edot_limpa['coord']
    r = nova_ronda(c, edot_limpa['id'], observacoes='=HYPERLINK("http://evil.example","QA")')
    c.post(f'/rounds/{r["id"]}/encerrar', json={})
    data = c.get('/reports/rondas.xlsx').content
    sheet = zipfile.ZipFile(io.BytesIO(data)).read('xl/worksheets/sheet1.xml').decode()
    assert '<f>' not in sheet, 'célula gravada como fórmula'


def test_relatorio_csv_sem_formula_injection(mundo, edot_limpa):
    c = edot_limpa['coord']
    novo_paciente(c, edot_limpa['id'], nome='=cmd|QA')
    t = c.get('/reports/pacientes.csv').text
    assert ';=cmd' not in t and '\n=cmd' not in t, 'campo iniciado por = sem neutralização'


@pytest.mark.parametrize('rel', RELS)
def test_relatorio_escopo_membro_ignora_filtros(mundo, rel, cenario):
    t = mundo.membro_b1.get(f'/reports/{rel}.csv?edot_id={cenario["id"]}&opo_id={mundo.opo_a["id"]}').text
    assert cenario['hospital_nome'] not in t
