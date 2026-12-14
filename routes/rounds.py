from datetime import datetime, timedelta

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt
from sqlalchemy import or_

from models import db, Ronda, Paciente, EDOT, TURNOS
from routes import validacao as v
from routes.patients import validar_setor

# Ronda aberta há mais que isso não impede iniciar outra (ver iniciar_ronda).
JANELA_RONDA_ABERTA_HORAS = 12
JANELA_RONDA_ABERTA = timedelta(hours=JANELA_RONDA_ABERTA_HORAS)

MAX_CONTAGEM = 100000  # teto de sanidade para leitos/potenciais de uma ronda
TEXTO_LONGO = 5000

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
    """int >= 0 (até MAX_CONTAGEM); devolve None se inválido. Aceita string
    só de dígitos ("3"), por compatibilidade; recusa bool, float e o resto."""
    if isinstance(valor, str) and valor.strip().isdigit():
        valor = int(valor.strip())
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor if 0 <= valor <= MAX_CONTAGEM else None


def _geo(data):
    """Coordenadas opcionais da ronda, validadas por faixa."""
    return (
        v.numero(data, 'geo_lat', -90, 90, rotulo='latitude'),
        v.numero(data, 'geo_lng', -180, 180, rotulo='longitude'),
        v.numero(data, 'geo_precisao', 0, 1_000_000, rotulo='precisão'),
    )


def _turno(data, padrao=None):
    turno = data.get('turno', padrao)
    if not isinstance(turno, str) or turno not in TURNOS:
        raise v.ErroValidacao(f'Turno inválido. Opções: {", ".join(TURNOS)}')
    return turno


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
    opo_id  = v.param_int('opo_id')
    edot_id = v.param_int('edot_id')
    edot_ids = resolver_edot_ids(claims, opo_id=opo_id, edot_id=edot_id)
    if not edot_ids:
        edot_ids = [-1]

    query = Ronda.query.filter(Ronda.edot_id.in_(edot_ids))

    desde, ate, _ = resolver_periodo(request.args)
    if desde:
        query = query.filter(Ronda.data_inicio >= desde)
    if ate:
        query = query.filter(Ronda.data_inicio <= ate)

    page = v.param_int('page', 1, minimo=1, maximo=100000)
    per_page = min(max(v.param_int('per_page', 20), 1), 100)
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

    data = v.corpo_json()
    if data.get('edot_id') is not None:
        edot_id = v.inteiro(data, 'edot_id', minimo=1)
    else:
        edot_id = claims.get('edot_id')
    if not edot_id:
        return jsonify(erro='edot_id é obrigatório'), 400
    if not db.session.get(EDOT, edot_id):
        return jsonify(erro='EDOT não encontrada'), 404
    if not _check_edot_access(claims, edot_id):
        return jsonify(erro='Sem acesso a esta EDOT'), 403

    turno = _turno(data, 'plantao')
    setor_id = validar_setor(v.inteiro(data, 'setor_id', minimo=1), edot_id)
    lat, lng, precisao = _geo(data)
    observacoes = v.texto(data, 'observacoes', TEXTO_LONGO)

    # Uma ronda aberta por usuário e EDOT: a segunda costuma ser clique duplo
    # e duplica a contagem de rondas/leitos. Só conta ronda iniciada dentro da
    # janela de um plantão; rondas esquecidas abertas há mais tempo (legado de
    # antes da regra) não travam quem precisa iniciar a ronda de agora.
    limite = datetime.utcnow() - JANELA_RONDA_ABERTA
    aberta = Ronda.query.filter(
        Ronda.usuario_id == claims['user_id'],
        Ronda.edot_id == edot_id,
        Ronda.data_fim.is_(None),
        Ronda.data_inicio >= limite,
    ).order_by(Ronda.data_inicio.desc()).first()
    if aberta:
        return jsonify(erro='Você já tem uma ronda em andamento nesta EDOT, iniciada há menos de '
                            f'{JANELA_RONDA_ABERTA_HORAS} h. Encerre-a antes de iniciar outra.',
                       ronda_id=aberta.id), 409

    ronda = Ronda(
        edot_id=edot_id,
        usuario_id=claims['user_id'],
        setor_id=setor_id,
        turno=turno,
        data_inicio=datetime.utcnow(),
        observacoes=observacoes,
        geo_lat_inicio=lat,
        geo_lng_inicio=lng,
        geo_precisao_inicio=precisao,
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
    """Encerra uma ronda registrando o resultado.

    Mesmos perfis que podem iniciar ronda; a OPO só lê (e corrige via PUT).
    """
    claims = _get_claims()
    if claims.get('perfil') not in ('cet_admin', 'edot_coord', 'edot_membro'):
        return jsonify(erro='Sem permissão'), 403
    # Trava a linha da ronda até o commit: dois encerramentos simultâneos não
    # podem ambos passar pela checagem de data_fim (o segundo recebe 409).
    ronda = db.session.query(Ronda).filter_by(id=ronda_id).with_for_update().first()
    if not ronda:
        return jsonify(erro='Ronda não encontrada'), 404
    if not _check_edot_access(claims, ronda.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if ronda.data_fim:
        return jsonify(erro='Ronda já encerrada'), 409

    data = v.corpo_json()
    leitos = data.get('leitos_visitados')
    if leitos is not None:
        leitos = _inteiro_nao_negativo(leitos)
        if leitos is None:
            return jsonify(erro=f'leitos_visitados deve ser um inteiro entre 0 e {MAX_CONTAGEM}'), 400
    observacoes = v.texto(data, 'observacoes', TEXTO_LONGO)
    lat, lng, precisao = _geo(data)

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
    ronda.leitos_visitados = leitos
    ronda.potenciais_novos = novos
    ronda.potenciais_acompanhamento = acompanhamento
    ronda.potenciais_encontrados = total
    if 'observacoes' in data:
        ronda.observacoes = observacoes
    ronda.geo_lat_fim = lat
    ronda.geo_lng_fim = lng
    ronda.geo_precisao_fim = precisao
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

    if not ronda.data_fim:
        return jsonify(erro='Só é possível corrigir uma ronda encerrada'), 409

    data = v.corpo_json()
    for campo in ('potenciais_novos', 'potenciais_acompanhamento',
                  'potenciais_encontrados', 'leitos_visitados'):
        if campo in data:
            data[campo] = _inteiro_nao_negativo(data[campo])
            if data[campo] is None:
                return jsonify(erro=f'{campo} deve ser um inteiro entre 0 e {MAX_CONTAGEM}'), 400
    if 'turno' in data:
        ronda.turno = _turno(data)
    if 'observacoes' in data:
        ronda.observacoes = v.texto(data, 'observacoes', TEXTO_LONGO)
    if 'leitos_visitados' in data:
        ronda.leitos_visitados = data['leitos_visitados']

    # Potenciais: o total é sempre novos + acompanhamento quando as partes existem.
    tem_partes = 'potenciais_novos' in data or 'potenciais_acompanhamento' in data
    total_pedido = data.get('potenciais_encontrados')
    if tem_partes:
        novos = data.get('potenciais_novos', ronda.potenciais_novos)
        acomp = data.get('potenciais_acompanhamento', ronda.potenciais_acompanhamento)
        # Ronda legada (só total): a parte não informada é deduzida do total.
        if novos is None or acomp is None:
            base = total_pedido if total_pedido is not None else ronda.potenciais_encontrados
            conhecida = novos if novos is not None else acomp
            if base is None or base < conhecida:
                return jsonify(erro='Informe potenciais_novos e potenciais_acompanhamento'), 400
            if novos is None:
                novos = base - conhecida
            else:
                acomp = base - conhecida
        if total_pedido is not None and total_pedido != novos + acomp:
            return jsonify(erro='potenciais_encontrados deve ser igual a novos + acompanhamento'), 400
        ronda.potenciais_novos = novos
        ronda.potenciais_acompanhamento = acomp
        ronda.potenciais_encontrados = novos + acomp
    elif total_pedido is not None:
        if ronda.potenciais_novos is not None and ronda.potenciais_acompanhamento is not None \
                and total_pedido != ronda.potenciais_novos + ronda.potenciais_acompanhamento:
            return jsonify(erro='Para mudar o total, corrija potenciais_novos e '
                                'potenciais_acompanhamento (o total é a soma)'), 400
        ronda.potenciais_encontrados = total_pedido

    db.session.commit()
    return jsonify(ronda=ronda.to_dict()), 200
