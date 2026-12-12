
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity, get_jwt
from sqlalchemy import or_

from models import (
    db, Paciente, PacienteHistorico, Setor, Usuario, EDOT, Ronda, STATUS_PACIENTE, STATUS_ARQUIVAVEIS,
    TRANSICOES_STATUS, STATUS_INICIAL_PADRAO, STATUS_LABELS,
)
from routes import validacao as v

patients_bp = Blueprint('patients', __name__)

MUTABLE_FIELDS = (
    'nome',
    'setor_id',
    'causa_morte',
    'status',
    'data_nascimento',
    'data_internacao',
    'observacoes',
)


def _get_claims():
    return get_jwt()


def _check_edot_access(claims, edot_id):
    """True if the requesting user may access patients in edot_id."""
    perfil = claims.get('perfil')
    if perfil == 'cet_admin':
        return True
    if perfil == 'opo':
        edot = EDOT.query.get(edot_id)
        return edot is not None and edot.opo_id == claims.get('opo_id')
    return claims.get('edot_id') == edot_id


def _write_historico(paciente_id, usuario_id, campo, anterior, novo, obs=None):
    h = PacienteHistorico(
        paciente_id=paciente_id,
        usuario_id=usuario_id,
        campo_alterado=campo,
        valor_anterior=str(anterior) if anterior is not None else None,
        valor_novo=str(novo) if novo is not None else None,
        observacao=obs,
    )
    db.session.add(h)


TEXTO_LONGO = 5000


def validar_setor(setor_id, edot_id):
    """setor_id (opcional) precisa ser um setor ativo da mesma EDOT."""
    if setor_id is None:
        return None
    setor = db.session.get(Setor, setor_id)
    if not setor or setor.edot_id != edot_id or not setor.ativo:
        raise v.ErroValidacao('Setor inválido para esta EDOT')
    return setor_id


def _valor_campo(campo, data, edot_id):
    """Valida um campo editável do paciente e devolve o valor a gravar."""
    if campo == 'nome':
        return v.texto(data, 'nome', 200, obrig=True)
    if campo == 'setor_id':
        return validar_setor(v.inteiro(data, 'setor_id', minimo=1), edot_id)
    if campo in ('causa_morte', 'observacoes'):
        return v.texto(data, campo, TEXTO_LONGO)
    if campo == 'status':
        valor = data.get('status')
        # 'arquivado' só via POST /patients/<id>/arquivar.
        if not isinstance(valor, str) or valor not in STATUS_PACIENTE or valor == 'arquivado':
            raise v.ErroValidacao(f'Status inválido: {valor}')
        return valor
    if campo == 'data_nascimento':
        return v.data_iso(data, campo, permitir_futuro=False, rotulo='data de nascimento')
    if campo == 'data_internacao':
        return v.data_hora_iso(data, campo, permitir_futuro=False, rotulo='data de internação')
    raise ValueError(campo)


@patients_bp.route('/', methods=['GET'])
@jwt_required()
def listar_pacientes():
    """Lista pacientes, filtrada por perfil, OPO, Hospital e período."""
    from routes.report_utils import resolver_edot_ids, resolver_periodo

    claims = _get_claims()
    opo_id  = v.param_int('opo_id')
    edot_id = v.param_int('edot_id')
    edot_ids = resolver_edot_ids(claims, opo_id=opo_id, edot_id=edot_id)
    if not edot_ids:
        edot_ids = [-1]

    query = Paciente.query.filter_by(arquivado=False)
    query = query.filter(Paciente.edot_id.in_(edot_ids))

    desde, ate, _ = resolver_periodo(request.args)
    if desde:
        query = query.filter(Paciente.created_at >= desde)
    if ate:
        query = query.filter(Paciente.created_at <= ate)

    search = v.param_texto('search')
    if search:
        like = f'%{search}%'
        query = query.filter(
            or_(Paciente.nome.ilike(like), Paciente.prontuario.ilike(like))
        )

    status_filter = v.param_texto('status', 30)
    if status_filter:
        query = query.filter_by(status=status_filter)

    page = v.param_int('page', 1, minimo=1, maximo=100000)
    per_page = min(max(v.param_int('per_page', 20), 1), 100)
    pagination = query.order_by(Paciente.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify(
        pacientes=[p.to_dict() for p in pagination.items],
        total=pagination.total,
        pages=pagination.pages,
        page=pagination.page,
    ), 200


@patients_bp.route('/', methods=['POST'])
@jwt_required()
def criar_paciente():
    """Cria um novo paciente. Apenas edot_coord e edot_membro."""
    claims = _get_claims()
    if claims.get('perfil') not in ('edot_coord', 'edot_membro'):
        return jsonify(erro='Sem permissão'), 403

    data = v.corpo_json()
    required = ('nome', 'prontuario', 'edot_id')
    missing = [f for f in required if data.get(f) in (None, '')]
    if missing:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(missing)}'), 400

    edot_id = v.inteiro(data, 'edot_id', obrig=True, minimo=1)
    if not _check_edot_access(claims, edot_id):
        return jsonify(erro='Sem acesso a esta EDOT'), 403

    nome = v.texto(data, 'nome', 200, obrig=True)
    prontuario = v.texto(data, 'prontuario', 50, obrig=True).upper()
    setor_id = _valor_campo('setor_id', data, edot_id)
    causa_morte = _valor_campo('causa_morte', data, edot_id)
    observacoes = _valor_campo('observacoes', data, edot_id)
    data_nascimento = _valor_campo('data_nascimento', data, edot_id)
    data_internacao = _valor_campo('data_internacao', data, edot_id)

    # Arquivados não contam: o caso pode voltar a ser acompanhado com novo cadastro.
    if Paciente.query.filter_by(nome=nome, prontuario=prontuario, edot_id=edot_id, arquivado=False).first():
        return jsonify(erro='Paciente com estas iniciais e prontuário já cadastrado nesta EDOT'), 409

    conflito_pront = Paciente.query.filter_by(prontuario=prontuario, edot_id=edot_id).filter_by(arquivado=False).first()
    if conflito_pront:
        return jsonify(
            erro=f'Prontuário {prontuario} já pertence ao paciente "{conflito_pront.nome}" nesta EDOT'
        ), 409

    status = _valor_campo('status', data, edot_id) if 'status' in data else STATUS_INICIAL_PADRAO

    # Vínculo opcional com a ronda em que o caso foi encontrado: precisa ser
    # uma ronda aberta da mesma EDOT.
    ronda_id = data.get('ronda_id')
    if ronda_id is not None:
        ronda = db.session.get(Ronda, ronda_id) if isinstance(ronda_id, int) and not isinstance(ronda_id, bool) else None
        if not ronda or ronda.edot_id != edot_id:
            return jsonify(erro='Ronda inválida para esta EDOT'), 400
        if ronda.data_fim:
            return jsonify(erro='Ronda já encerrada'), 409

    paciente = Paciente(
        nome=nome,
        prontuario=prontuario,
        edot_id=edot_id,
        setor_id=setor_id,
        causa_morte=causa_morte,
        status=status,
        data_nascimento=data_nascimento,
        data_internacao=data_internacao,
        observacoes=observacoes,
        ronda_id=ronda_id,
        created_by=claims['user_id'],
    )
    db.session.add(paciente)
    db.session.flush()
    _write_historico(paciente.id, claims['user_id'], 'criacao', None, paciente.status)
    db.session.commit()
    return jsonify(paciente=paciente.to_dict()), 201


@patients_bp.route('/<int:paciente_id>', methods=['GET'])
@jwt_required()
def obter_paciente(paciente_id):
    """Retorna um paciente com histórico completo."""
    claims = _get_claims()
    paciente = Paciente.query.get_or_404(paciente_id)
    if not _check_edot_access(claims, paciente.edot_id):
        return jsonify(erro='Sem acesso'), 403
    return jsonify(paciente=paciente.to_dict(include_historico=True)), 200


@patients_bp.route('/<int:paciente_id>', methods=['PUT'])
@jwt_required()
def atualizar_paciente(paciente_id):
    """Atualiza campos do paciente e registra histórico por campo alterado."""
    claims = _get_claims()
    if claims.get('perfil') not in ('edot_coord', 'edot_membro', 'opo'):
        return jsonify(erro='Sem permissão'), 403

    paciente = Paciente.query.get_or_404(paciente_id)
    if not _check_edot_access(claims, paciente.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if paciente.arquivado:
        return jsonify(erro='Paciente arquivado não pode ser editado'), 409

    data = v.corpo_json()

    for campo in MUTABLE_FIELDS:
        if campo not in data:
            continue

        valor_novo = _valor_campo(campo, data, paciente.edot_id)
        if campo == 'status' and valor_novo != paciente.status \
                and valor_novo not in TRANSICOES_STATUS.get(paciente.status, ()):
            db.session.rollback()
            return jsonify(erro=_erro_transicao(paciente.status, valor_novo)), 409

        valor_anterior = getattr(paciente, campo)
        if str(valor_anterior) != str(valor_novo):
            _write_historico(
                paciente.id, claims['user_id'], campo, valor_anterior, valor_novo
            )
            setattr(paciente, campo, valor_novo)

    paciente.updated_by = claims['user_id']
    db.session.commit()
    return jsonify(paciente=paciente.to_dict()), 200


@patients_bp.route('/<int:paciente_id>/arquivar', methods=['POST'])
@jwt_required()
def arquivar_paciente(paciente_id):
    """Arquiva (soft delete) um paciente."""
    claims = _get_claims()
    if claims.get('perfil') not in ('edot_coord', 'edot_membro'):
        return jsonify(erro='Sem permissão'), 403

    paciente = Paciente.query.get_or_404(paciente_id)
    if not _check_edot_access(claims, paciente.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if paciente.arquivado:
        return jsonify(erro='Paciente já arquivado'), 409
    if paciente.status not in STATUS_ARQUIVAVEIS:
        return jsonify(erro='Paciente só pode ser arquivado quando em status: ' + _lista_status(STATUS_ARQUIVAVEIS)), 409

    data = v.corpo_json()
    _write_historico(
        paciente.id, claims['user_id'], 'arquivado',
        False, True, obs=v.texto(data, 'motivo', TEXTO_LONGO),
    )
    paciente.arquivado = True
    paciente.status = 'arquivado'
    paciente.updated_by = claims['user_id']
    db.session.commit()
    return jsonify(mensagem='Paciente arquivado com sucesso'), 200


@patients_bp.route('/<int:paciente_id>/desarquivar', methods=['POST'])
@jwt_required()
def desarquivar_paciente(paciente_id):
    """Desfaz um arquivamento feito por engano (edot_coord da EDOT do paciente).

    O paciente volta ao status que tinha antes de ser arquivado. Recusa (409)
    se já existir um cadastro ativo com o mesmo nome e prontuário, ou com o
    mesmo prontuário, na EDOT.
    """
    claims = _get_claims()
    if claims.get('perfil') != 'edot_coord':
        return jsonify(erro='Sem permissão'), 403

    paciente = Paciente.query.get_or_404(paciente_id)
    if not _check_edot_access(claims, paciente.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if not paciente.arquivado:
        return jsonify(erro='Paciente não está arquivado'), 409

    conflito = Paciente.query.filter(
        Paciente.edot_id == paciente.edot_id,
        Paciente.prontuario == paciente.prontuario,
        Paciente.arquivado == False,  # noqa: E712
        Paciente.id != paciente.id,
    ).first()
    if conflito:
        return jsonify(
            erro=f'Já existe cadastro ativo com o prontuário {paciente.prontuario} nesta EDOT '
                 f'("{conflito.nome}"). Arquive-o antes de desarquivar este.'
        ), 409

    data = v.corpo_json()
    status_anterior = _status_antes_do_arquivamento(paciente.id)
    _write_historico(
        paciente.id, claims['user_id'], 'arquivado',
        True, False, obs=v.texto(data, 'motivo', TEXTO_LONGO),
    )
    paciente.arquivado = False
    paciente.status = status_anterior
    paciente.updated_by = claims['user_id']
    db.session.commit()
    return jsonify(paciente=paciente.to_dict()), 200


def _status_antes_do_arquivamento(paciente_id):
    """Último status registrado no histórico (o arquivamento não grava 'status')."""
    ultimo = (
        PacienteHistorico.query
        .filter(PacienteHistorico.paciente_id == paciente_id,
                PacienteHistorico.campo_alterado.in_(('status', 'criacao')))
        .order_by(PacienteHistorico.created_at.desc(), PacienteHistorico.id.desc())
        .first()
    )
    valor = ultimo.valor_novo if ultimo else None
    if valor in TRANSICOES_STATUS:
        return valor
    # Histórico ausente/incoerente: volta a um status arquivável genérico,
    # que permite arquivar de novo sem burlar a máquina de estados.
    return 'me_sem_confirmacao'


def _lista_status(status):
    ordem = [s for s in STATUS_PACIENTE if s in status]
    nomes = [STATUS_LABELS.get(s, s) for s in ordem]
    return ', '.join(nomes[:-1]) + ' ou ' + nomes[-1] if len(nomes) > 1 else ''.join(nomes)


def _erro_transicao(atual, novo):
    proximos = TRANSICOES_STATUS.get(atual, set())
    base = f'Transição de status não permitida: {STATUS_LABELS.get(atual, atual)} → {STATUS_LABELS.get(novo, novo)}.'
    if not proximos:
        return base + ' Este é um status final.'
    return base + ' Próximos status possíveis: ' + _lista_status(proximos) + '.'


@patients_bp.route('/<int:paciente_id>/historico', methods=['GET'])
@jwt_required()
def historico_paciente(paciente_id):
    """Retorna o histórico de alterações de um paciente."""
    claims = _get_claims()
    paciente = Paciente.query.get_or_404(paciente_id)
    if not _check_edot_access(claims, paciente.edot_id):
        return jsonify(erro='Sem acesso'), 403

    historico = (
        PacienteHistorico.query
        .filter_by(paciente_id=paciente_id)
        .order_by(PacienteHistorico.created_at.desc())
        .all()
    )
    return jsonify(historico=[h.to_dict() for h in historico]), 200
