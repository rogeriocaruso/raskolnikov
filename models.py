from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

db = SQLAlchemy()

PERFIS = ('cet_admin', 'opo', 'edot_coord', 'edot_membro')
STATUS_PACIENTE = (
    'sedacao_continua',
    'sedacao_pausada',
    'acompanhamento',
    'pausar_acompanhamento',
    'protocolo_me',
    'me_sem_confirmacao',
    'me_confirmado',
    'me_com_doacao',
    'me_cim',
    'me_naf',
    'pcr_antes_doacao',
    'arquivado',
)
STATUS_ARQUIVAVEIS = {
    'pausar_acompanhamento',
    'me_sem_confirmacao',
    'me_confirmado',
    'me_com_doacao',
    'me_cim',
    'me_naf',
    'pcr_antes_doacao',
}
# Máquina de estados do paciente: para cada status, os próximos permitidos via
# PUT /patients/<id>. Espelha botoesAtualizacaoStatus() em frontend/js/ronda.js.
# 'arquivado' não aparece aqui: só se chega a ele por POST /patients/<id>/arquivar
# (a partir de STATUS_ARQUIVAVEIS).
TRANSICOES_STATUS = {
    'sedacao_continua':      {'sedacao_pausada'},
    'sedacao_pausada':       {'protocolo_me', 'acompanhamento'},
    'acompanhamento':        {'sedacao_continua', 'pausar_acompanhamento'},
    'pausar_acompanhamento': {'protocolo_me'},
    'protocolo_me':          {'me_sem_confirmacao', 'me_confirmado'},
    'me_sem_confirmacao':    set(),
    'me_confirmado':         {'me_com_doacao', 'me_cim', 'me_naf', 'pcr_antes_doacao'},
    'me_com_doacao':         set(),
    'me_cim':                set(),
    'me_naf':                set(),
    'pcr_antes_doacao':      set(),
}
STATUS_INICIAL_PADRAO = 'sedacao_continua'
STATUS_LABELS = {
    'sedacao_continua':      'Sedação Contínua',
    'sedacao_pausada':       'Sedação Pausada',
    'acompanhamento':        'Acompanhamento',
    'pausar_acompanhamento': 'Acompanhamento Pausado',
    'protocolo_me':          'Protocolo M.E. em Andamento',
    'me_sem_confirmacao':    'M.E. Sem Confirmação',
    'me_confirmado':         'M.E. Confirmado',
    'me_com_doacao':         'M.E. Com Doação',
    'me_cim':                'C.I.M.',
    'me_naf':                'N.A.F.',
    'pcr_antes_doacao':      'PCR antes da Doação',
    'arquivado':             'Arquivado',
}
TURNOS = ('manha', 'tarde', 'noite', 'plantao')


class OPO(db.Model):
    __tablename__ = 'opo'

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    sigla = db.Column(db.String(20), nullable=False, unique=True)
    estado = db.Column(db.String(2), nullable=False)
    ativo = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    edots = db.relationship('EDOT', back_populates='opo', lazy='dynamic')

    def to_dict(self):
        return dict(
            id=self.id,
            nome=self.nome,
            sigla=self.sigla,
            estado=self.estado,
            ativo=self.ativo,
        )


class EDOT(db.Model):
    __tablename__ = 'edot'

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    sigla = db.Column(db.String(20), nullable=False)
    hospital_nome = db.Column(db.String(200), nullable=False)
    opo_id = db.Column(db.Integer, db.ForeignKey('opo.id'), nullable=False)
    ativo = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    opo = db.relationship('OPO', back_populates='edots')
    pacientes = db.relationship('Paciente', back_populates='edot', lazy='dynamic')
    setores = db.relationship('Setor', back_populates='edot', lazy='dynamic')

    def to_dict(self):
        return dict(
            id=self.id,
            nome=self.nome,
            sigla=self.sigla,
            hospital_nome=self.hospital_nome,
            opo_id=self.opo_id,
            opo_nome=self.opo.nome if self.opo else None,
            opo_sigla=self.opo.sigla if self.opo else None,
            ativo=self.ativo,
        )


class Setor(db.Model):
    __tablename__ = 'setor'

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    descricao = db.Column(db.Text, nullable=True)
    edot_id = db.Column(db.Integer, db.ForeignKey('edot.id'), nullable=False)
    ativo = db.Column(db.Boolean, default=True, nullable=False)

    edot = db.relationship('EDOT', back_populates='setores')

    def to_dict(self):
        return dict(
            id=self.id,
            nome=self.nome,
            descricao=self.descricao,
            edot_id=self.edot_id,
            edot_nome=self.edot.hospital_nome if self.edot else None,
            edot_sigla=self.edot.sigla if self.edot else None,
            ativo=self.ativo,
        )


class Usuario(db.Model):
    __tablename__ = 'usuario'

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False, unique=True)
    senha_hash = db.Column(db.String(256), nullable=False)
    perfil = db.Column(db.String(30), nullable=False)
    edot_id = db.Column(db.Integer, db.ForeignKey('edot.id'), nullable=True)
    opo_id = db.Column(db.Integer, db.ForeignKey('opo.id'), nullable=True)
    ativo = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def check_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)

    edot = db.relationship('EDOT', foreign_keys=[edot_id])
    opo  = db.relationship('OPO',  foreign_keys=[opo_id])

    def to_dict(self):
        return dict(
            id=self.id,
            nome=self.nome,
            email=self.email,
            perfil=self.perfil,
            edot_id=self.edot_id,
            edot_nome=self.edot.hospital_nome if self.edot else None,
            opo_id=self.opo_id,
            opo_nome=self.opo.nome if self.opo else None,
            ativo=self.ativo,
        )


class Paciente(db.Model):
    __tablename__ = 'paciente'

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(200), nullable=False)
    data_nascimento = db.Column(db.Date, nullable=True)
    prontuario = db.Column(db.String(50), nullable=False)
    edot_id = db.Column(db.Integer, db.ForeignKey('edot.id'), nullable=False)
    setor_id = db.Column(db.Integer, db.ForeignKey('setor.id'), nullable=True)
    causa_morte = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), nullable=False, default='sedacao_continua')
    data_internacao = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    arquivado = db.Column(db.Boolean, default=False, nullable=False)
    observacoes = db.Column(db.Text, nullable=True)
    # Ronda em que o caso foi registrado (nulo para cadastros fora de ronda
    # e para pacientes anteriores a esta coluna).
    ronda_id = db.Column(db.Integer, db.ForeignKey('ronda.id'), nullable=True)

    edot = db.relationship('EDOT', back_populates='pacientes')
    setor = db.relationship('Setor')
    historico = db.relationship(
        'PacienteHistorico',
        back_populates='paciente',
        order_by='PacienteHistorico.created_at',
    )

    __table_args__ = (
        # Únicos só entre os NÃO arquivados: um caso arquivado não impede o
        # recadastro do mesmo paciente (bug M8 da QA). Ver _migrar_unicidade_paciente.
        db.Index('uq_paciente_ativo', 'nome', 'prontuario', 'edot_id', unique=True,
                 postgresql_where=db.text('NOT arquivado'),
                 sqlite_where=db.text('NOT arquivado')),
    )

    def to_dict(self, include_historico=False):
        d = dict(
            id=self.id,
            nome=self.nome,
            data_nascimento=self.data_nascimento.isoformat() if self.data_nascimento else None,
            prontuario=self.prontuario,
            edot_id=self.edot_id,
            edot_nome=self.edot.hospital_nome if self.edot else None,
            edot_sigla=self.edot.sigla if self.edot else None,
            setor_id=self.setor_id,
            setor_nome=self.setor.nome if self.setor else None,
            causa_morte=self.causa_morte,
            status=self.status,
            data_internacao=self.data_internacao.isoformat() if self.data_internacao else None,
            created_by=self.created_by,
            updated_by=self.updated_by,
            created_at=self.created_at.isoformat(),
            updated_at=self.updated_at.isoformat() if self.updated_at else None,
            arquivado=self.arquivado,
            observacoes=self.observacoes,
            ronda_id=self.ronda_id,
        )
        if include_historico:
            d['historico'] = [h.to_dict() for h in self.historico]
        return d


class PacienteHistorico(db.Model):
    __tablename__ = 'paciente_historico'

    id = db.Column(db.Integer, primary_key=True)
    paciente_id = db.Column(db.Integer, db.ForeignKey('paciente.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    campo_alterado = db.Column(db.String(60), nullable=False)
    valor_anterior = db.Column(db.Text, nullable=True)
    valor_novo = db.Column(db.Text, nullable=True)
    observacao = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    paciente = db.relationship('Paciente', back_populates='historico')
    usuario = db.relationship('Usuario')

    def to_dict(self):
        return dict(
            id=self.id,
            paciente_id=self.paciente_id,
            usuario_id=self.usuario_id,
            campo_alterado=self.campo_alterado,
            valor_anterior=self.valor_anterior,
            valor_novo=self.valor_novo,
            observacao=self.observacao,
            created_at=self.created_at.isoformat(),
        )


RESULTADO_ENTREVISTA = ('autorizacao', 'naf', 'cim')
TECIDOS_ENTREVISTA   = ('corneas', 'pele', 'ossos')


class EntrevistaFamiliar(db.Model):
    __tablename__ = 'entrevista_familiar'

    id          = db.Column(db.Integer, primary_key=True)
    edot_id     = db.Column(db.Integer, db.ForeignKey('edot.id'), nullable=False)
    iniciais    = db.Column(db.String(20),  nullable=False)
    prontuario  = db.Column(db.String(50),  nullable=False)
    idade       = db.Column(db.Integer,     nullable=True)
    diagnostico = db.Column(db.String(200), nullable=True)
    local_obito = db.Column(db.String(150), nullable=True)
    data_obito  = db.Column(db.DateTime,    nullable=True)
    data_entrevista = db.Column(db.DateTime, nullable=True)
    resultado   = db.Column(db.String(20),  nullable=False)   # 'autorizacao' | 'naf' | 'cim'
    cim_absoluta = db.Column(db.Boolean, default=False)       # etapa anterior à entrevista
    cim_motivo   = db.Column(db.Text, nullable=True)          # motivo quando há CIM absoluta
    tecidos     = db.Column(db.String(100), nullable=True)    # texto livre / lista csv
    observacoes = db.Column(db.Text,        nullable=True)
    arquivado   = db.Column(db.Boolean, default=False, nullable=False)
    created_by  = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    updated_by  = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    edot           = db.relationship('EDOT')
    criador        = db.relationship('Usuario', foreign_keys=[created_by])
    atualizador    = db.relationship('Usuario', foreign_keys=[updated_by])

    def to_dict(self):
        return dict(
            id=self.id,
            edot_id=self.edot_id,
            edot_nome=self.edot.hospital_nome if self.edot else None,
            iniciais=self.iniciais,
            prontuario=self.prontuario,
            idade=self.idade,
            diagnostico=self.diagnostico,
            local_obito=self.local_obito,
            data_obito=self.data_obito.isoformat() if self.data_obito else None,
            data_entrevista=self.data_entrevista.isoformat() if self.data_entrevista else None,
            resultado=self.resultado,
            cim_absoluta=bool(self.cim_absoluta),
            cim_motivo=self.cim_motivo,
            tecidos=self.tecidos,
            observacoes=self.observacoes,
            arquivado=self.arquivado,
            created_by=self.created_by,
            criador_nome=self.criador.nome if self.criador else None,
            updated_by=self.updated_by,
            created_at=self.created_at.isoformat(),
            updated_at=self.updated_at.isoformat() if self.updated_at else None,
        )


class Ronda(db.Model):
    __tablename__ = 'ronda'

    id = db.Column(db.Integer, primary_key=True)
    edot_id = db.Column(db.Integer, db.ForeignKey('edot.id'), nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    setor_id = db.Column(db.Integer, db.ForeignKey('setor.id'), nullable=True)
    turno = db.Column(db.String(20), nullable=False, default='plantao')
    data_inicio = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    data_fim = db.Column(db.DateTime, nullable=True)
    observacoes = db.Column(db.Text, nullable=True)
    leitos_visitados = db.Column(db.Integer, nullable=True)
    # Total = novos + em acompanhamento (mantido para relatórios existentes)
    potenciais_encontrados = db.Column(db.Integer, nullable=False, default=0)
    # Casos registrados nesta ronda (Paciente.ronda_id == id)
    potenciais_novos = db.Column(db.Integer, nullable=True)
    # Casos anteriores da EDOT que seguem ativos (não arquivados) no encerramento
    potenciais_acompanhamento = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Geolocalização — capturada pelo navegador ao iniciar e ao encerrar a ronda
    geo_lat_inicio = db.Column(db.Float, nullable=True)
    geo_lng_inicio = db.Column(db.Float, nullable=True)
    geo_precisao_inicio = db.Column(db.Float, nullable=True)   # metros
    geo_lat_fim = db.Column(db.Float, nullable=True)
    geo_lng_fim = db.Column(db.Float, nullable=True)
    geo_precisao_fim = db.Column(db.Float, nullable=True)

    edot = db.relationship('EDOT')
    usuario = db.relationship('Usuario')
    setor = db.relationship('Setor')

    def to_dict(self):
        return dict(
            id=self.id,
            edot_id=self.edot_id,
            edot_nome=self.edot.hospital_nome if self.edot else None,
            edot_sigla=self.edot.sigla if self.edot else None,
            usuario_id=self.usuario_id,
            usuario_nome=self.usuario.nome if self.usuario else None,
            setor_id=self.setor_id,
            turno=self.turno,
            data_inicio=self.data_inicio.isoformat(),
            data_fim=self.data_fim.isoformat() if self.data_fim else None,
            observacoes=self.observacoes,
            leitos_visitados=self.leitos_visitados,
            potenciais_encontrados=self.potenciais_encontrados,
            potenciais_novos=self.potenciais_novos,
            potenciais_acompanhamento=self.potenciais_acompanhamento,
            created_at=self.created_at.isoformat(),
            geo_lat_inicio=self.geo_lat_inicio,
            geo_lng_inicio=self.geo_lng_inicio,
            geo_precisao_inicio=self.geo_precisao_inicio,
            geo_lat_fim=self.geo_lat_fim,
            geo_lng_fim=self.geo_lng_fim,
            geo_precisao_fim=self.geo_precisao_fim,
        )
