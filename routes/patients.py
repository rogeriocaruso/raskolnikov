from datetime import date, datetime

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity, get_jwt
from sqlalchemy import or_

from models import db, Paciente, PacienteHistorico, Setor, Usuario, EDOT, Ronda, STATUS_PACIENTE, STATUS_ARQUIVAVEIS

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


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _parse_datetime(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


@patients_bp.route('/', methods=['GET'])
@jwt_required()
def listar_pacientes():
    """Lista pacientes, filtrada por perfil, OPO, Hospital e período."""
    from routes.report_utils import resolver_edot_ids, resolver_periodo

    claims = _get_claims()
    opo_id  = request.args.get('opo_id', type=int)
    edot_id = request.args.get('edot_id', type=int)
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

    search = request.args.get('search', '').strip()
    if search:
        like = f'%{search}%'
        query = query.filter(
            or_(Paciente.nome.ilike(like), Paciente.prontuario.ilike(like))
        )

    status_filter = request.args.get('status')
    if status_filter:
        query = query.filter_by(status=status_filter)

    page = request.args.get('page', 1, type=int)
    per_page = min(request.args.get('per_page', 20, type=int), 100)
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
    """Cria um novo paciente. Apenas edot_coord, edot_membro e cet_admin."""
    claims = _get_claims()
    if claims.get('perfil') not in ('edot_coord', 'edot_membro'):
        return jsonify(erro='Sem permissão'), 403

    data = request.get_json(silent=True) or {}
    required = ('nome', 'prontuario', 'edot_id')
    missing = [f for f in required if not data.get(f)]
    if missing:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(missing)}'), 400

    edot_id = data['edot_id']
    if not _check_edot_access(claims, edot_id):
        return jsonify(erro='Sem acesso a esta EDOT'), 403

    nome = data['nome'].strip()
    prontuario = data['prontuario'].upper().strip()

    if Paciente.query.filter_by(nome=nome, prontuario=prontuario, edot_id=edot_id).first():
        return jsonify(erro='Paciente com estas iniciais e prontuário já cadastrado nesta EDOT'), 409

    conflito_pront = Paciente.query.filter_by(prontuario=prontuario, edot_id=edot_id).filter_by(arquivado=False).first()
    if conflito_pront:
        return jsonify(
            erro=f'Prontuário {prontuario} já pertence ao paciente "{conflito_pront.nome}" nesta EDOT'
        ), 409

    status = data.get('status', 'potencial_doador')
    if status not in STATUS_PACIENTE:
        return jsonify(erro=f'Status inválido: {status}'), 400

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
        setor_id=data.get('setor_id'),
        causa_morte=data.get('causa_morte'),
        status=status,
        data_nascimento=_parse_date(data.get('data_nascimento')),
        data_internacao=_parse_datetime(data.get('data_internacao')),
        observacoes=data.get('observacoes'),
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

    data = request.get_json(silent=True) or {}

    for campo in MUTABLE_FIELDS:
        if campo not in data:
            continue

        valor_novo = data[campo]

        if campo == 'status' and valor_novo not in STATUS_PACIENTE:
            return jsonify(erro=f'Status inválido: {valor_novo}'), 400

        if campo == 'data_nascimento':
            valor_novo = _parse_date(valor_novo)
        elif campo == 'data_internacao':
            valor_novo = _parse_datetime(valor_novo)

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
        return jsonify(erro='Paciente só pode ser arquivado quando em status: M.E. Sem Confirmação, M.E. Confirmado, M.E. Com Doação ou M.E. Sem Doação'), 409

    data = request.get_json(silent=True) or {}
    _write_historico(
        paciente.id, claims['user_id'], 'arquivado',
        False, True, obs=data.get('motivo'),
    )
    paciente.arquivado = True
    paciente.status = 'arquivado'
    paciente.updated_by = claims['user_id']
    db.session.commit()
    return jsonify(mensagem='Paciente arquivado com sucesso'), 200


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
