"""Login, tokens (ausente/inválido/forjado/expirado), troca de senha, revogação."""
import base64
import secrets
import json
import os
import time

import pytest
import requests

from conftest import Api, BASE_URL, JWT_SECRET, jwt_hs256, login, requer_jwt_secret



def _b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()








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


@requer_jwt_secret
def test_token_expirado_rejeitado(mundo):
    agora = int(time.time())
    tok = jwt_hs256({'sub': str(mundo.membro_a1.id), 'perfil': 'edot_membro',
                      'user_id': mundo.membro_a1.id, 'edot_id': mundo.edot_a1['id'],
                      'iat': agora - 7200, 'nbf': agora - 7200, 'exp': agora - 3600,
                      'type': 'access', 'fresh': False, 'jti': 'x'},
                    JWT_SECRET)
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
    r_post = u.post('/patients/', json={'nome': 'QA-ZZ', 'prontuario': 'QA-DESAT' + u.usuario['email'][7:15],
                                        'edot_id': u.edot_id, 'status': 'sedacao_continua'})
    assert r_get.status_code in (401, 403), 'usuário desativado ainda lista pacientes'
    assert r_post.status_code in (401, 403), 'usuário desativado ainda cria pacientes'


def test_token_reflete_troca_de_edot(mundo, fresh_user):
    """Se o admin move o usuário para outra EDOT, o token antigo não deveria
    continuar dando acesso à EDOT anterior (claims ficam congelados por 8h)."""
    u = fresh_user()  # EDOT A1
    p = mundo.coord_a1.post('/patients/', json={
        'nome': 'QA-TR', 'prontuario': 'QA-TROCA' + u.usuario['email'][7:15],
        'edot_id': mundo.edot_a1['id'], 'status': 'sedacao_continua'}).json()['paciente']
    assert mundo.admin.put(f'/admin/usuarios/{u.id}',
                           json={'edot_id': mundo.edot_b1['id']}).status_code == 200
    r = u.get(f'/patients/{p["id"]}')
    # 401 = sessão invalidada pela revalidação do token no banco (PR de segurança)
    assert r.status_code in (401, 403), 'token antigo ainda acessa paciente da EDOT anterior'


def test_alterar_senha_fluxo(fresh_user):
    u = fresh_user()
    assert u.post('/auth/alterar-senha', json={'senha_atual': 'errada', 'nova_senha': 'abcdef'}).status_code == 403
    assert u.post('/auth/alterar-senha', json={'senha_atual': u.senha, 'nova_senha': '123'}).status_code == 400
    assert u.post('/auth/alterar-senha', json={}).status_code == 400
    assert u.post('/auth/alterar-senha', json={'senha_atual': u.senha, 'nova_senha': 'QA-nova-senha'}).status_code == 200
    login(u.usuario['email'], 'QA-nova-senha')


@pytest.mark.parametrize('corpo', [
    {'senha_atual': 123, 'nova_senha': 'abcdefgh'},
    {'senha_atual': 'x', 'nova_senha': 12345678},
    {'senha_atual': 'x', 'nova_senha': ['a'] * 8},
])
def test_alterar_senha_tipos_errados_sem_500(mundo, corpo):
    r = mundo.membro_a1.post('/auth/alterar-senha', json=corpo)
    assert r.status_code in (400, 403), f'{r.status_code}: {r.text[:200]}'


def test_token_de_admin_desativado_perde_poderes_de_admin(mundo, fresh_user):
    """Um cet_admin desativado continua com o token válido por até 8h e pode
    criar usuários/admins (só os endpoints operacionais consultam o banco)."""
    adm2 = fresh_user('cet_admin')
    assert mundo.admin.post(f'/admin/usuarios/{adm2.id}/desativar').status_code == 200
    r = adm2.post('/admin/usuarios', json={'nome': 'QA-backdoor', 'email': f'qa-tmp-bd-{adm2.id}@qa.test',
                                           'senha': 'QA-' + secrets.token_urlsafe(12), 'perfil': 'edot_membro',
                                           'edot_id': mundo.edot_a1['id']})
    assert r.status_code in (401, 403), f'admin desativado criou usuário: {r.status_code}'
