"""Login, tokens (ausente/inválido/forjado/expirado), troca de senha, revogação."""
import base64
import json
import os
import time

import pytest
import requests

from conftest import Api, BASE_URL, login

PROTEGIDOS = [
    ('GET', '/patients/'), ('POST', '/patients/'), ('GET', '/patients/1'),
    ('PUT', '/patients/1'), ('POST', '/patients/1/arquivar'), ('GET', '/patients/1/historico'),
    ('GET', '/rounds/'), ('POST', '/rounds/'), ('GET', '/rounds/1'), ('PUT', '/rounds/1'),
    ('POST', '/rounds/1/encerrar'),
    ('GET', '/stats/'), ('GET', '/stats/edots'),
    ('GET', '/admin/usuarios'), ('POST', '/admin/usuarios'), ('PUT', '/admin/usuarios/1'),
    ('POST', '/admin/usuarios/1/desativar'), ('GET', '/admin/edots'), ('POST', '/admin/edots'),
    ('GET', '/admin/opos'), ('GET', '/admin/setores'), ('POST', '/admin/setores'),
    ('GET', '/entrevistas/'), ('POST', '/entrevistas/'), ('GET', '/entrevistas/1'),
    ('PUT', '/entrevistas/1'), ('POST', '/entrevistas/1/arquivar'), ('GET', '/entrevistas/stats'),
    ('GET', '/reports/pacientes.csv'), ('GET', '/reports/rondas.xlsx'),
    ('GET', '/reports/tecidos.pdf'), ('GET', '/reports/dashboard.csv'),
    ('POST', '/auth/alterar-senha'),
]


def _b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()


@pytest.mark.parametrize('metodo,caminho', PROTEGIDOS)
def test_sem_token_401(anon, metodo, caminho):
    assert anon.req(metodo, caminho, json={}).status_code == 401


@pytest.mark.parametrize('metodo,caminho', PROTEGIDOS[:8] + PROTEGIDOS[-3:])
@pytest.mark.parametrize('token', ['lixo', 'a.b.c', '', 'Bearer x'])
def test_token_invalido_rejeitado(base_url, metodo, caminho, token):
    r = requests.request(metodo, BASE_URL + caminho, json={},
                         headers={'Authorization': f'Bearer {token}'})
    assert r.status_code in (401, 422), r.text


def test_token_alg_none_rejeitado(base_url, mundo):
    """Token com alg=none e claims de cet_admin não pode ser aceito."""
    agora = int(time.time())
    tok = _b64({'alg': 'none', 'typ': 'JWT'}) + '.' + _b64({
        'sub': str(mundo.admin.id), 'perfil': 'cet_admin', 'user_id': mundo.admin.id,
        'iat': agora, 'nbf': agora, 'exp': agora + 3600, 'type': 'access', 'fresh': False,
        'jti': 'x'}) + '.'
    r = requests.get(BASE_URL + '/admin/usuarios', headers={'Authorization': f'Bearer {tok}'})
    assert r.status_code in (401, 422)


def test_token_com_assinatura_adulterada(mundo):
    """Trocar o payload (perfil→cet_admin) mantendo a assinatura original deve falhar."""
    h, p, s = mundo.membro_a1.token.split('.')
    claims = json.loads(base64.urlsafe_b64decode(p + '=' * (-len(p) % 4)))
    claims['perfil'] = 'cet_admin'
    tok = f'{h}.{_b64(claims)}.{s}'
    r = requests.get(BASE_URL + '/admin/usuarios', headers={'Authorization': f'Bearer {tok}'})
    assert r.status_code in (401, 422)


@pytest.mark.skipif(not os.environ.get('QA_JWT_SECRET'), reason='requer QA_JWT_SECRET')
def test_token_expirado_rejeitado(mundo):
    import jwt  # PyJWT (dependência do flask-jwt-extended)
    agora = int(time.time())
    tok = jwt.encode({'sub': str(mundo.membro_a1.id), 'perfil': 'edot_membro',
                      'user_id': mundo.membro_a1.id, 'edot_id': mundo.edot_a1['id'],
                      'iat': agora - 7200, 'nbf': agora - 7200, 'exp': agora - 3600,
                      'type': 'access', 'fresh': False, 'jti': 'x'},
                     os.environ['QA_JWT_SECRET'], algorithm='HS256')
    r = requests.get(BASE_URL + '/patients/', headers={'Authorization': f'Bearer {tok}'})
    assert r.status_code == 401


def test_login_ok_retorna_usuario_sem_hash(mundo):
    email, senha = mundo.senhas['membroa1']
    r = requests.post(BASE_URL + '/auth/login', json={'email': email.upper(), 'senha': senha})
    assert r.status_code == 200
    assert 'senha_hash' not in r.text
    assert r.json()['usuario']['perfil'] == 'edot_membro'


@pytest.mark.parametrize('corpo', [
    {}, {'email': ''}, {'email': 'x@y'}, {'senha': 'x'},
    {'email': 'naoexiste@qa.test', 'senha': 'x'},
])
def test_login_invalido_4xx(anon, corpo):
    r = anon.post('/auth/login', json=corpo)
    assert r.status_code in (400, 401)


@pytest.mark.parametrize('corpo', [
    {'email': 123, 'senha': 'x'},
    {'email': None, 'senha': 'x'},
    {'email': ['a'], 'senha': 'x'},
    {'email': 'admin@cet.gov.br', 'senha': 123},
    {'email': 'admin@cet.gov.br', 'senha': None},
    [1, 2],
    'texto',
])
def test_login_tipos_errados_nao_geram_500(anon, corpo):
    """Tipos errados no corpo do login devem retornar 400/401, nunca 500."""
    r = anon.post('/auth/login', json=corpo)
    assert r.status_code in (400, 401), f'{r.status_code}: {r.text[:200]}'


def test_login_json_malformado(anon):
    r = anon.post('/auth/login', data='{"email":', headers={'Content-Type': 'application/json'})
    assert r.status_code == 400


def test_login_usuario_desativado(mundo, fresh_user):
    u = fresh_user()
    mundo.admin.post(f'/admin/usuarios/{u.id}/desativar')
    r = requests.post(BASE_URL + '/auth/login',
                      json={'email': u.usuario['email'], 'senha': u.senha})
    assert r.status_code == 401


def test_token_de_usuario_desativado_perde_acesso(mundo, fresh_user):
    """Depois que um usuário é desativado, o token já emitido (válido por 8h)
    não deveria continuar lendo/escrevendo dados de pacientes."""
    u = fresh_user()
    assert u.get('/patients/').status_code == 200
    assert mundo.admin.post(f'/admin/usuarios/{u.id}/desativar').status_code == 200
    r_get = u.get('/patients/')
    r_post = u.post('/patients/', json={'nome': 'ZZ', 'prontuario': 'DESAT' + u.usuario['email'][7:15],
                                        'edot_id': u.edot_id, 'status': 'sedacao_continua'})
    assert r_get.status_code in (401, 403), 'usuário desativado ainda lista pacientes'
    assert r_post.status_code in (401, 403), 'usuário desativado ainda cria pacientes'


def test_token_reflete_troca_de_edot(mundo, fresh_user):
    """Se o admin move o usuário para outra EDOT, o token antigo não deveria
    continuar dando acesso à EDOT anterior (claims ficam congelados por 8h)."""
    u = fresh_user()  # EDOT A1
    p = mundo.coord_a1.post('/patients/', json={
        'nome': 'TR', 'prontuario': 'TROCA' + u.usuario['email'][7:15],
        'edot_id': mundo.edot_a1['id'], 'status': 'sedacao_continua'}).json()['paciente']
    assert mundo.admin.put(f'/admin/usuarios/{u.id}',
                           json={'edot_id': mundo.edot_b1['id']}).status_code == 200
    r = u.get(f'/patients/{p["id"]}')
    assert r.status_code == 403, 'token antigo ainda acessa paciente da EDOT anterior'


def test_alterar_senha_fluxo(fresh_user):
    u = fresh_user()
    assert u.post('/auth/alterar-senha', json={'senha_atual': 'errada', 'nova_senha': 'abcdef'}).status_code == 403
    assert u.post('/auth/alterar-senha', json={'senha_atual': u.senha, 'nova_senha': '123'}).status_code == 400
    assert u.post('/auth/alterar-senha', json={}).status_code == 400
    assert u.post('/auth/alterar-senha', json={'senha_atual': u.senha, 'nova_senha': 'nova-senha-qa'}).status_code == 200
    login(u.usuario['email'], 'nova-senha-qa')


@pytest.mark.parametrize('corpo', [
    {'senha_atual': 123, 'nova_senha': 'abcdefgh'},
    {'senha_atual': 'x', 'nova_senha': 12345678},
    {'senha_atual': 'x', 'nova_senha': ['a'] * 8},
])
def test_alterar_senha_tipos_errados_sem_500(mundo, corpo):
    r = mundo.membro_a1.post('/auth/alterar-senha', json=corpo)
    assert r.status_code in (400, 403), f'{r.status_code}: {r.text[:200]}'
