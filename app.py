import os
from flask import Flask, jsonify, send_from_directory, request
from functools import wraps
from flask_jwt_extended import JWTManager, verify_jwt_in_request, get_jwt_identity
from flask_migrate import Migrate
from flask_cors import CORS
from config import config_map
from models import db

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), 'frontend')


def _migrar_colunas(db):
    """Adiciona colunas novas em tabelas já existentes (idempotente).

    Cada ALTER roda em sua PRÓPRIA transação: no PostgreSQL uma transação
    abortada invalida o commit inteiro, então uma migração que falha não pode
    desfazer as demais. (Era essa a causa de as colunas de CIM sumirem: o
    DROP TABLE do SQLite abortava a transação compartilhada no Postgres.)
    """
    from sqlalchemy import inspect, text
    try:
        inspector = inspect(db.engine)
    except Exception as e:
        print(f'[migração] inspeção falhou (ignorado): {e}')
        return

    novas = {
        'ronda': [
            ('geo_lat_inicio',    'FLOAT'),
            ('geo_lng_inicio',    'FLOAT'),
            ('geo_precisao_inicio', 'FLOAT'),
            ('geo_lat_fim',       'FLOAT'),
            ('geo_lng_fim',       'FLOAT'),
            ('geo_precisao_fim',  'FLOAT'),
            ('potenciais_novos',          'INTEGER'),
            ('potenciais_acompanhamento', 'INTEGER'),
        ],
        'paciente': [
            ('ronda_id', 'INTEGER REFERENCES ronda(id)'),
        ],
        'entrevista_familiar': [
            ('cim_absoluta', 'BOOLEAN'),
            ('cim_motivo',   'TEXT'),
        ],
    }
    for tabela, colunas in novas.items():
        try:
            existentes = {c['name'] for c in inspector.get_columns(tabela)}
        except Exception:
            continue  # tabela ainda não existe
        for col, tipo in colunas:
            if col in existentes:
                continue
            try:
                with db.engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE {tabela} ADD COLUMN {col} {tipo}'))
                print(f'[migração] {tabela}.{col} adicionada')
            except Exception as e:
                print(f'[migração] {tabela}.{col} falhou (ignorado): {e}')

    _migrar_constraint_paciente(db, inspector)
    _migrar_unicidade_paciente(db)


def _migrar_unicidade_paciente(db):
    """Troca a unicidade total do paciente por um índice único parcial, só entre
    os não arquivados (bug M8 da QA: arquivado bloqueava o recadastro).

    Ordem segura, cada passo na sua transação: cria o índice novo e só então
    remove as constraints antigas. Se o índice falhar (dados duplicados entre
    ativos), as constraints antigas ficam e nada muda. Idempotente.
    No SQLite a constraint antiga é parte do CREATE TABLE e não pode ser
    removida sem recriar a tabela; bancos SQLite locais antigos seguem com a
    regra antiga (bancos novos já nascem só com o índice parcial).
    """
    from sqlalchemy import text
    try:
        with db.engine.begin() as conn:
            conn.execute(text(
                'CREATE UNIQUE INDEX IF NOT EXISTS uq_paciente_ativo '
                'ON paciente (nome, prontuario, edot_id) WHERE NOT arquivado'))
    except Exception as e:
        print(f'[migração] índice uq_paciente_ativo falhou (constraints antigas mantidas): {e}')
        return
    if db.engine.dialect.name != 'postgresql':
        return
    for nome in ('uq_nome_prontuario_edot', 'uq_prontuario_edot'):
        try:
            with db.engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE paciente DROP CONSTRAINT IF EXISTS {nome}'))
        except Exception as e:
            print(f'[migração] remoção de {nome} falhou (ignorado): {e}')


def _migrar_constraint_paciente(db, inspector):
    """Atualiza a constraint de unicidade do paciente para (nome, prontuario,
    edot_id). A recriação de tabela só é válida no SQLite; no PostgreSQL esse
    DROP TABLE quebra as FKs e aborta a transação, então NÃO deve rodar — a
    constraint antiga (prontuario, edot_id) permanece, mais restritiva e
    inofensiva (a duplicidade por iniciais já é checada em routes/patients.py).
    """
    from sqlalchemy import text
    if db.engine.dialect.name != 'sqlite':
        return
    try:
        idxs = {i['name'] for i in inspector.get_indexes('paciente')}
        if 'uq_nome_prontuario_edot' in idxs or 'uq_prontuario_edot' not in idxs:
            return  # já migrado ou constraint customizada — nada a fazer
        print('[migração] atualizando constraint de unicidade da tabela paciente...')
        with db.engine.begin() as conn:
            conn.execute(text("CREATE TABLE paciente_new AS SELECT * FROM paciente"))
            conn.execute(text("DROP TABLE paciente"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS paciente (
                    id INTEGER NOT NULL PRIMARY KEY,
                    nome VARCHAR(200) NOT NULL,
                    data_nascimento DATE,
                    prontuario VARCHAR(50) NOT NULL,
                    edot_id INTEGER NOT NULL REFERENCES edot(id),
                    setor_id INTEGER REFERENCES setor(id),
                    causa_morte TEXT,
                    status VARCHAR(30) NOT NULL DEFAULT 'potencial_doador',
                    data_internacao DATETIME,
                    created_by INTEGER NOT NULL REFERENCES usuario(id),
                    updated_by INTEGER REFERENCES usuario(id),
                    created_at DATETIME,
                    updated_at DATETIME,
                    arquivado BOOLEAN NOT NULL DEFAULT 0,
                    observacoes TEXT,
                    ronda_id INTEGER REFERENCES ronda(id),
                    CONSTRAINT uq_nome_prontuario_edot UNIQUE (nome, prontuario, edot_id)
                )
            """))
            conn.execute(text("INSERT INTO paciente SELECT * FROM paciente_new"))
            conn.execute(text("DROP TABLE paciente_new"))
        print('[migração] constraint de unicidade do paciente atualizada.')
    except Exception as e:
        print(f'[migração] constraint paciente erro (ignorado): {e}')


# Valores de fallback definidos em config.py. Servem só para desenvolvimento:
# quem conhece o código-fonte consegue assinar um JWT válido com eles.
_SEGREDOS_PADRAO = {
    'SECRET_KEY': 'dev-secret-change-me',
    'JWT_SECRET_KEY': 'jwt-secret-change-me',
}


def _exigir_segredos(app):
    """Em produção, recusa subir com SECRET_KEY/JWT_SECRET_KEY ausentes ou com
    os valores padrão do código. Falhar no boot é preferível a rodar com uma
    chave pública, que permitiria forjar tokens de qualquer perfil (cet_admin)."""
    invalidos = [
        nome for nome, padrao in _SEGREDOS_PADRAO.items()
        if not app.config.get(nome) or app.config.get(nome) == padrao
    ]
    if invalidos:
        raise RuntimeError(
            'Configuração insegura: defina ' + ', '.join(invalidos)
            + ' nas variáveis de ambiente (valores longos e aleatórios). '
            'Ex.: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )


def _usuario_cet_admin_logado():
    """Valida o JWT da requisição e confirma no banco que o usuário existe,
    está ativo e é cet_admin. Retorna (usuario, None) ou (None, resposta_erro).
    Consulta o banco (e não só os claims do token) para que um admin
    desativado ou rebaixado perca o acesso na hora, sem esperar o token expirar."""
    from models import Usuario
    try:
        verify_jwt_in_request()
    except Exception:
        return None, (jsonify(erro='Login necessário (token ausente ou inválido)'), 401)
    try:
        usuario = db.session.get(Usuario, int(get_jwt_identity()))
    except (TypeError, ValueError):
        usuario = None
    if not usuario or not usuario.ativo or usuario.perfil != 'cet_admin':
        return None, (jsonify(erro='Acesso restrito a cet_admin'), 403)
    return usuario, None


def _registrar_revalidacao_token(jwt):
    """A cada requisição autenticada, confere o token contra o banco.

    As rotas autorizam pelos claims do JWT (perfil, edot_id, opo_id), que valem
    por 8h. Sem esta checagem, um usuário desativado, rebaixado ou movido de EDOT
    continuaria agindo com os poderes antigos até o token expirar. Custa uma
    consulta por chave primária por requisição.
    """
    from models import Usuario

    @jwt.token_in_blocklist_loader
    def _token_invalidado(_header, payload):
        try:
            usuario = db.session.get(Usuario, int(payload.get('sub')))
        except (TypeError, ValueError):
            return True
        if not usuario or not usuario.ativo:
            return True
        return (
            payload.get('perfil') != usuario.perfil
            or payload.get('edot_id') != usuario.edot_id
            or payload.get('opo_id') != usuario.opo_id
        )

    @jwt.revoked_token_loader
    def _token_revogado(_header, _payload):
        return jsonify(erro='Sessão expirada: faça login novamente'), 401


def exige_cet_admin(fn):
    """Protege um endpoint operacional: exige login com perfil cet_admin."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        _, erro = _usuario_cet_admin_logado()
        if erro:
            return erro
        return fn(*args, **kwargs)
    return wrapper


def _registrar_tratamento_de_erros(app):
    """Entrada inválida vira 4xx com {"erro": ...}, nunca 500.

    ErroValidacao vem dos helpers de routes/validacao.py. DataError/IntegrityError
    são a rede de segurança para o que escapar da validação explícita: no Postgres
    eles só acontecem por valor recusado pelo banco (tamanho, tipo, chave
    estrangeira inexistente, duplicidade). A sessão é revertida antes de responder.
    """
    from sqlalchemy.exc import DataError, IntegrityError
    from routes.validacao import ErroValidacao

    @app.errorhandler(ErroValidacao)
    def _erro_validacao(e):
        db.session.rollback()
        return jsonify(erro=e.mensagem), e.status

    @app.errorhandler(DataError)
    def _erro_dado(e):
        db.session.rollback()
        app.logger.warning('DataError tratado como 400: %s', e.orig)
        return jsonify(erro='Valor inválido para algum campo (tipo ou tamanho)'), 400

    @app.errorhandler(IntegrityError)
    def _erro_integridade(e):
        db.session.rollback()
        nome = type(getattr(e, 'orig', None)).__name__
        app.logger.warning('IntegrityError tratado como 4xx: %s', e.orig)
        if 'Unique' in nome or 'UNIQUE' in str(e.orig):
            return jsonify(erro='Registro duplicado'), 409
        return jsonify(erro='Referência inválida ou campo obrigatório ausente'), 400


def create_app(env=None):
    app = Flask(__name__)
    env = env or os.environ.get('FLASK_ENV', 'default')
    app.config.from_object(config_map[env])
    if env == 'production':
        _exigir_segredos(app)

    db.init_app(app)
    jwt = JWTManager(app)
    _registrar_revalidacao_token(jwt)
    _registrar_tratamento_de_erros(app)
    Migrate(app, db)
    _configurar_cors(app)
    _registrar_cabecalhos_seguranca(app)

    # Cria tabelas que ainda não existem e adiciona colunas novas.
    # Try/except SEPARADOS: se create_all falhar, a migração de colunas ainda roda.
    with app.app_context():
        try:
            db.create_all()
        except Exception as e:
            print(f'[startup] create_all erro (ignorado): {e}')
        try:
            _migrar_colunas(db)
        except Exception as e:
            print(f'[startup] migração erro (ignorado): {e}')

    from routes.auth import auth_bp
    from routes.patients import patients_bp
    from routes.rounds import rounds_bp
    from routes.stats import stats_bp
    from routes.admin import admin_bp
    from routes.entrevistas import entrevistas_bp
    from routes.reports import reports_bp
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(patients_bp, url_prefix='/patients')
    app.register_blueprint(rounds_bp, url_prefix='/rounds')
    app.register_blueprint(stats_bp, url_prefix='/stats')
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(entrevistas_bp, url_prefix='/entrevistas')
    app.register_blueprint(reports_bp, url_prefix='/reports')

    @app.route('/health')
    def health():
        return jsonify(
            status='ok',
            version='v2',
            environment=os.environ.get('RAILWAY_ENVIRONMENT_NAME', 'local'),
            commit=(os.environ.get('RAILWAY_GIT_COMMIT_SHA', '') or '')[:7] or None,
        ), 200

    @app.route('/debug')
    @exige_cet_admin
    def debug():
        try:
            from models import Usuario
            total_usuarios = Usuario.query.count()
            db_url = app.config.get('SQLALCHEMY_DATABASE_URI', '')
            tipo_banco = 'postgresql' if 'postgresql' in db_url else 'sqlite'
            admin_existe = Usuario.query.filter_by(perfil='cet_admin', ativo=True).first() is not None
            return jsonify(
                banco=tipo_banco,
                flask_env=os.environ.get('FLASK_ENV', 'nao definido'),
                total_usuarios=total_usuarios,
                admin_existe=admin_existe,
            ), 200
        except Exception as e:
            return jsonify(erro=str(e)), 500

    @app.route('/criar-admin', methods=['GET', 'POST'])
    def criar_admin():
        """Cria o PRIMEIRO cet_admin de um banco novo (bootstrap).

        Só funciona enquanto não existe nenhum cet_admin ativo. Exige POST com
        {"email", "senha", "nome"?}: não há mais senha padrão no código.
        Depois do bootstrap, novos usuários são criados em /admin/usuarios.
        """
        from models import Usuario
        if Usuario.query.filter_by(perfil='cet_admin', ativo=True).first():
            _, erro = _usuario_cet_admin_logado()
            if erro:
                return erro
            return jsonify(erro='Já existe cet_admin ativo. Crie usuários pela '
                                'tela de Administração (/admin/usuarios).'), 409

        if request.method == 'GET':
            return jsonify(
                mensagem='Nenhum cet_admin ativo. Envie POST com JSON '
                         '{"email": "...", "senha": "...", "nome": "..."} '
                         '(senha com 10+ caracteres) para criar o primeiro admin.'
            ), 200

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(erro='Envie um JSON com email e senha'), 400
        email = data.get('email')
        senha = data.get('senha')
        nome = data.get('nome') or 'Administrador CET'
        if not isinstance(email, str) or '@' not in email.strip():
            return jsonify(erro='email inválido'), 400
        if not isinstance(senha, str) or len(senha) < 10:
            return jsonify(erro='senha deve ter no mínimo 10 caracteres'), 400
        if not isinstance(nome, str):
            return jsonify(erro='nome inválido'), 400
        email = email.strip().lower()

        existente = Usuario.query.filter_by(email=email).first()
        if existente:
            # E-mail já existe (ex.: admin antigo desativado): reativa e
            # promove com a senha nova, em vez de criar duplicado.
            existente.perfil = 'cet_admin'
            existente.ativo = True
            existente.set_senha(senha)
            admin = existente
        else:
            admin = Usuario(nome=nome.strip() or 'Administrador CET',
                            email=email, perfil='cet_admin')
            admin.set_senha(senha)
            db.session.add(admin)
        db.session.commit()
        return jsonify(mensagem='Admin criado com sucesso', email=admin.email), 201

    # ── Frontend estático ──────────────────────────────────────────────────
    def _sem_cache(resp):
        # Força revalidação por ETag a cada carga, para que HTML e JS/CSS nunca
        # fiquem dessincronizados em cache do navegador/CDN após um deploy.
        resp.headers['Cache-Control'] = 'no-cache'
        return resp

    @app.route('/')
    def index():
        return _sem_cache(send_from_directory(FRONTEND_DIR, 'index.html'))

    @app.route('/dashboard')
    @app.route('/ronda')
    @app.route('/paciente')
    @app.route('/entrevista')
    @app.route('/stats')
    @app.route('/admin')
    @app.route('/tutorial')
    @app.route('/treinamento')
    def frontend_pages():
        page = request.path.lstrip('/') or 'dashboard'
        return _sem_cache(send_from_directory(FRONTEND_DIR, f'{page}.html'))

    @app.route('/static/css/<path:filename>')
    def static_css(filename):
        return _sem_cache(send_from_directory(os.path.join(FRONTEND_DIR, 'css'), filename))

    @app.route('/static/js/<path:filename>')
    def static_js(filename):
        return _sem_cache(send_from_directory(os.path.join(FRONTEND_DIR, 'js'), filename))

    @app.route('/rodar-migracao', methods=['GET', 'POST'])
    @exige_cet_admin
    def rodar_migracao():
        """Força a migração de colunas e retorna o estado atual da tabela
        entrevista_familiar — gatilho manual/verificação (idempotente)."""
        try:
            _migrar_colunas(db)
            from sqlalchemy import inspect
            cols = sorted(c['name'] for c in inspect(db.engine).get_columns('entrevista_familiar'))
            tem_cim = 'cim_absoluta' in cols and 'cim_motivo' in cols
            return jsonify(
                mensagem='Migração executada',
                entrevista_familiar_colunas=cols,
                cim_ok=tem_cim,
            ), 200
        except Exception as e:
            return jsonify(erro=str(e)), 500

    @app.route('/rodar-seed', methods=['GET', 'POST'])
    @exige_cet_admin
    def rodar_seed():
        try:
            from seed import seed, seed_setores
            seed()
            setores_criados = seed_setores()
            from models import OPO, EDOT
            total_opos  = OPO.query.count()
            total_edots = EDOT.query.count()
            return jsonify(
                mensagem=f'Seed concluído! {total_opos} OPOs, {total_edots} EDOTs, {setores_criados} setores criados.'
            ), 200
        except Exception as e:
            return jsonify(erro=str(e)), 500

    return app


def _configurar_cors(app):
    """CORS só para origens listadas em CORS_ORIGINS (separadas por vírgula).

    O frontend é servido pela mesma origem da API e não precisa de CORS. Antes,
    `CORS(app)` liberava qualquer origem (bug M10 da QA).
    """
    origens = [o.strip() for o in os.environ.get('CORS_ORIGINS', '').split(',') if o.strip()]
    if origens:
        CORS(app, origins=origens)


def _registrar_cabecalhos_seguranca(app):
    """Cabeçalhos de segurança em todas as respostas (bug B9 da QA).

    Sem CSP completa: o frontend ainda usa handlers inline, então só
    `frame-ancestors` (anti-clickjacking) entra na política por enquanto.
    """
    @app.after_request
    def _cabecalhos(resp):
        h = resp.headers
        h.setdefault('X-Content-Type-Options', 'nosniff')
        h.setdefault('X-Frame-Options', 'DENY')
        h.setdefault('Content-Security-Policy', "frame-ancestors 'none'")
        h.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        # Atrás do proxy do Railway o TLS termina antes do gunicorn: o esquema
        # original vem em X-Forwarded-Proto.
        https = request.is_secure or request.headers.get('X-Forwarded-Proto', '').split(',')[0].strip() == 'https'
        if https:
            h.setdefault('Strict-Transport-Security', 'max-age=31536000')
        return resp
