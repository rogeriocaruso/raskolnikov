"""PR D do plano de QA: CORS restrito (M10) e cabeçalhos de segurança (B9)."""


def test_cors_nao_libera_origem_arbitraria(client):
    r = client.options('/patients/', headers={
        'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'GET',
        'Access-Control-Request-Headers': 'authorization'})
    assert 'Access-Control-Allow-Origin' not in r.headers
    assert 'Access-Control-Allow-Origin' not in client.get('/health', headers={'Origin': 'https://evil.example'}).headers


def test_cors_com_origem_configurada(tmp_path, monkeypatch):
    import config
    from app import create_app
    monkeypatch.setattr(config.DevelopmentConfig, 'SQLALCHEMY_DATABASE_URI', f"sqlite:///{tmp_path / 'c.db'}")
    monkeypatch.setattr(config.DevelopmentConfig, 'SQLALCHEMY_ECHO', False)
    monkeypatch.setenv('CORS_ORIGINS', 'https://painel.example, https://outro.example')
    c = create_app('development').test_client()
    ok = c.get('/health', headers={'Origin': 'https://painel.example'})
    assert ok.headers.get('Access-Control-Allow-Origin') == 'https://painel.example'
    ruim = c.get('/health', headers={'Origin': 'https://evil.example'})
    assert 'Access-Control-Allow-Origin' not in ruim.headers


def test_cabecalhos_de_seguranca(client):
    for url in ('/', '/health', '/static/js/api.js'):
        h = client.get(url).headers
        assert h['X-Content-Type-Options'] == 'nosniff', url
        assert h['X-Frame-Options'] == 'DENY', url
        assert "frame-ancestors 'none'" in h['Content-Security-Policy'], url
        assert 'Strict-Transport-Security' not in h, url


def test_hsts_atras_de_proxy_https(client):
    h = client.get('/health', headers={'X-Forwarded-Proto': 'https'}).headers
    assert h['Strict-Transport-Security'].startswith('max-age=')
