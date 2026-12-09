from datetime import datetime

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt
from sqlalchemy import or_

from models import db, Ronda, Paciente, EDOT, TURNOS

rounds_bp = Blueprint('rounds', __name__)


def _contagem_sugerida(ronda):
    """Contagem usada para pré-preencher o encerramento da ronda.

    - novos: casos registrados nesta ronda (Paciente.ronda_id).
    - acompanhamento: demais casos da EDOT que seguem ativos (não arquivados).
    """
    novos = Paciente.query.filter_by(ronda_id=ronda.id).count()
    acompanhamento = Paciente.query.filter(
        Paciente.edot_id == ronda.edot_id,
        Paciente.arquivado.is_(False),
        or_(Paciente.ronda_id.is_(None), Paciente.ronda_id != ronda.id),
    ).count()
    return {'novos': novos, 'acompanhamento': acompanhamento}


def _inteiro_nao_negativo(valor):
    """Converte para int >= 0; devolve None se inválido."""
    if isinstance(valor, bool):
        return None
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 and n == float(valor) else None


def _get_claims():
    return get_jwt()


def _check_edot_access(claims, edot_id):
    perfil = claims.get('perfil')
    if perfil == 'cet_admin':
        return True
    if perfil == 'opo':
        edot = EDOT.query.get(edot_id)
        return edot is not None and edot.opo_id == claims.get('opo_id')
    return claims.get('edot_id') == edot_id


@rounds_bp.route('/', methods=['GET'])
@jwt_required()
def listar_rondas():
    """Lista rondas filtradas por perfil, OPO, Hospital e período."""
    from routes.report_utils import resolver_edot_ids, resolver_periodo

    claims = _get_claims()
    opo_id  = request.args.get('opo_id', type=int)
    edot_id = request.args.get('edot_id', type=int)
    edot_ids = resolver_edot_ids(claims, opo_id=opo_id, edot_id=edot_id)
    if not edot_ids:
        edot_ids = [-1]

    query = Ronda.query.filter(Ronda.edot_id.in_(edot_ids))

    desde, ate, _ = resolver_periodo(request.args)
    if desde:
        query = query.filter(Ronda.data_inicio >= desde)
    if ate:
        query = query.filter(Ronda.data_inicio <= ate)

    page = request.args.get('page', 1, type=int)
    per_page = min(request.args.get('per_page', 20, type=int), 100)
    pagination = query.order_by(Ronda.data_inicio.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify(
        rondas=[r.to_dict() for r in pagination.items],
        total=pagination.total,
        pages=pagination.pages,
        page=pagination.page,
    ), 200


@rounds_bp.route('/', methods=['POST'])
@jwt_required()
def iniciar_ronda():
    """Inicia uma nova ronda."""
    claims = _get_claims()
    if claims.get('perfil') not in ('cet_admin', 'edot_coord', 'edot_membro'):
        return jsonify(erro='Sem permissão'), 403

    data = request.get_json(silent=True) or {}
    edot_id = data.get('edot_id') or claims.get('edot_id')
    if not edot_id:
        return jsonify(erro='edot_id é obrigatório'), 400
    if not _check_edot_access(claims, edot_id):
        return jsonify(erro='Sem acesso a esta EDOT'), 403

    turno = data.get('turno', 'plantao')
    if turno not in TURNOS:
        return jsonify(erro=f'Turno inválido. Opções: {", ".join(TURNOS)}'), 400

    ronda = Ronda(
        edot_id=edot_id,
        usuario_id=claims['user_id'],
        setor_id=data.get('setor_id'),
        turno=turno,
        data_inicio=datetime.utcnow(),
        observacoes=data.get('observacoes'),
        geo_lat_inicio=data.get('geo_lat'),
        geo_lng_inicio=data.get('geo_lng'),
        geo_precisao_inicio=data.get('geo_precisao'),
    )
    db.session.add(ronda)
    db.session.commit()
    return jsonify(ronda=ronda.to_dict()), 201


@rounds_bp.route('/<int:ronda_id>', methods=['GET'])
@jwt_required()
def obter_ronda(ronda_id):
    """Retorna uma ronda com seus pacientes registrados."""
    claims = _get_claims()
    ronda = Ronda.query.get_or_404(ronda_id)
    if not _check_edot_access(claims, ronda.edot_id):
        return jsonify(erro='Sem acesso'), 403

    pacientes = Paciente.query.filter_by(edot_id=ronda.edot_id, arquivado=False).all()
    return jsonify(
        ronda=ronda.to_dict(),
        pacientes_edot=[p.to_dict() for p in pacientes],
        contagem_sugerida=_contagem_sugerida(ronda),
    ), 200


@rounds_bp.route('/<int:ronda_id>/encerrar', methods=['POST'])
@jwt_required()
def encerrar_ronda(ronda_id):
    """Encerra uma ronda registrando o resultado."""
    claims = _get_claims()
    ronda = Ronda.query.get_or_404(ronda_id)
    if not _check_edot_access(claims, ronda.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if ronda.data_fim:
        return jsonify(erro='Ronda já encerrada'), 409

    data = request.get_json(silent=True) or {}

    # Novos + em acompanhamento. O que não vier no pedido é preenchido com a
    # contagem automática. Cliente antigo que só envia o total continua aceito.
    sugerida = _contagem_sugerida(ronda)
    if 'potenciais_novos' not in data and 'potenciais_acompanhamento' not in data \
            and 'potenciais_encontrados' in data:
        total = _inteiro_nao_negativo(data['potenciais_encontrados'])
        if total is None:
            return jsonify(erro='potenciais_encontrados deve ser um inteiro >= 0'), 400
        novos = acompanhamento = None
    else:
        novos = _inteiro_nao_negativo(data.get('potenciais_novos', sugerida['novos']))
        acompanhamento = _inteiro_nao_negativo(
            data.get('potenciais_acompanhamento', sugerida['acompanhamento']))
        if novos is None or acompanhamento is None:
            return jsonify(erro='Novos e em acompanhamento devem ser inteiros >= 0'), 400
        total = novos + acompanhamento

    ronda.data_fim = datetime.utcnow()
    ronda.leitos_visitados = data.get('leitos_visitados')
    ronda.potenciais_novos = novos
    ronda.potenciais_acompanhamento = acompanhamento
    ronda.potenciais_encontrados = total
    ronda.observacoes = data.get('observacoes', ronda.observacoes)
    ronda.geo_lat_fim = data.get('geo_lat')
    ronda.geo_lng_fim = data.get('geo_lng')
    ronda.geo_precisao_fim = data.get('geo_precisao')
    db.session.commit()
    return jsonify(ronda=ronda.to_dict()), 200


@rounds_bp.route('/<int:ronda_id>', methods=['PUT'])
@jwt_required()
def corrigir_ronda(ronda_id):
    """Corrige campos de uma ronda encerrada. Restrito a cet_admin e opo."""
    claims = _get_claims()
    if claims.get('perfil') not in ('cet_admin', 'opo'):
        return jsonify(erro='Sem permissão'), 403

    ronda = Ronda.query.get_or_404(ronda_id)
    if not _check_edot_access(claims, ronda.edot_id):
        return jsonify(erro='Sem acesso'), 403

    data = request.get_json(silent=True) or {}
    for campo in ('potenciais_novos', 'potenciais_acompanhamento'):
        if campo in data and _inteiro_nao_negativo(data[campo]) is None:
            return jsonify(erro=f'{campo} deve ser um inteiro >= 0'), 400
    if 'turno' in data and data['turno'] not in TURNOS:
        return jsonify(erro=f'Turno inválido. Opções: {", ".join(TURNOS)}'), 400

    campos_editaveis = ('leitos_visitados', 'potenciais_encontrados', 'observacoes', 'turno',
                        'potenciais_novos', 'potenciais_acompanhamento')
    for campo in campos_editaveis:
        if campo in data:
            setattr(ronda, campo, data[campo])

    # Mantém o total coerente quando as partes foram informadas
    if ronda.potenciais_novos is not None and ronda.potenciais_acompanhamento is not None:
        ronda.potenciais_encontrados = ronda.potenciais_novos + ronda.potenciais_acompanhamento

    db.session.commit()
    return jsonify(ronda=ronda.to_dict()), 200
