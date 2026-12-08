import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """App com SQLite temporário e isolado por teste."""
    import config
    from app import create_app
    from models import db

    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setattr(config.DevelopmentConfig, 'SQLALCHEMY_DATABASE_URI', url)
    monkeypatch.setattr(config.DevelopmentConfig, 'SQLALCHEMY_ECHO', False)
    # connect_timeout só existe no psycopg2; o sqlite3 o rejeita. Enquanto
    # config.py não separa as opções por banco (PR #5), o teste as fixa aqui.
    monkeypatch.setattr(
        config.DevelopmentConfig, 'SQLALCHEMY_ENGINE_OPTIONS', {'pool_pre_ping': True}
    )
    app = create_app('development')
    app.config['TESTING'] = True
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def criar_usuario(app):
    from models import db, Usuario

    def _criar(email, perfil, senha='senha-teste', **extra):
        with app.app_context():
            u = Usuario(nome=email, email=email, perfil=perfil, **extra)
            u.set_senha(senha)
            db.session.add(u)
            db.session.commit()
            return u.id
    return _criar


@pytest.fixture()
def login(client):
    def _login(email, senha='senha-teste'):
        r = client.post('/auth/login', json={'email': email, 'senha': senha})
        assert r.status_code == 200, r.get_json()
        return {'Authorization': 'Bearer ' + r.get_json()['access_token']}
    return _login
