from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt
from sqlalchemy import func

from models import db, Paciente, Ronda, EDOT, EntrevistaFamiliar
from routes.report_utils import (
    resolver_edot_ids, resolver_periodo, contar_pacientes_status,
    ME_STAGE_STATUSES,
)

stats_bp = Blueprint('stats', __name__)


def _get_claims():
    return get_jwt()


def _edot_ids_for_claims(claims):
    perfil = claims.get('perfil')
    if perfil == 'cet_admin':
        return [e.id for e in EDOT.query.filter_by(ativo=True).all()]
    if perfil == 'opo':
        return [e.id for e in EDOT.query.filter_by(opo_id=claims.get('opo_id'), ativo=True).all()]
    return [claims.get('edot_id')]


def _taxa(num, den):
    return round(num / den * 100, 1) if den > 0 else None


@stats_bp.route('/', methods=['GET'])
@jwt_required()
def dashboard_stats():
    """Estatísticas do dashboard escaladas por perfil e filtros (OPO, Hospital, período)."""
    claims = _get_claims()
    opo_id  = request.args.get('opo_id', type=int)
    edot_id = request.args.get('edot_id', type=int)
    edot_ids = resolver_edot_ids(claims, opo_id=opo_id, edot_id=edot_id)
    if not edot_ids:
        edot_ids = [-1]  # nenhum acesso → resultados vazios

    # Período: data_inicio/data_fim explícitos ou `dias` (compat). Aplicado a tudo.
    desde, ate, _rot = resolver_periodo(request.args)
    # Informativo: só existe quando o período veio de `dias`. Sem filtro, todos
    # os blocos usam o período completo (antes rondas/leitos usavam 30 dias).
    dias = request.args.get('dias', type=int)
    dias = min(dias, 36500) if dias and dias > 0 and not (
        request.args.get('data_inicio') or request.args.get('data_fim')) else None

    # ── Captação de órgãos ──────────────────────────────────────────────────────
    qp = Paciente.query.filter(Paciente.edot_id.in_(edot_ids))
    if desde:
        qp = qp.filter(Paciente.created_at >= desde)
    if ate:
        qp = qp.filter(Paciente.created_at <= ate)
    possiveis_doadores = qp.count()

    # Notificação de M.E. = paciente que atingiu qualquer status da fase de M.E.
    # (inclui status de cadastro). Desfechos são subconjuntos → funil fecha.
    notificacoes_me = contar_pacientes_status(edot_ids, ME_STAGE_STATUSES, desde, ate)
    me_com_doacao   = contar_pacientes_status(edot_ids, 'me_com_doacao', desde, ate)
    total_pcr       = contar_pacientes_status(edot_ids, 'pcr_antes_doacao', desde, ate)
    total_cim       = contar_pacientes_status(edot_ids, 'me_cim', desde, ate)
    total_naf       = contar_pacientes_status(edot_ids, 'me_naf', desde, ate)

    # ── Tecidos / BTOH ──────────────────────────────────────────────────────────
    qe = EntrevistaFamiliar.query.filter(EntrevistaFamiliar.edot_id.in_(edot_ids))
    if desde:
        qe = qe.filter(EntrevistaFamiliar.created_at >= desde)
    if ate:
        qe = qe.filter(EntrevistaFamiliar.created_at <= ate)
    total_entrevistas = qe.count()
    autorizacoes_btoh = qe.filter(
        EntrevistaFamiliar.resultado == 'autorizacao'
    ).count()
    # Não efetivados = tudo que não é autorização (NAF + CIM).
    nao_efetivados_tecidos = total_entrevistas - autorizacoes_btoh

    # ── Métricas operacionais ───────────────────────────────────────────────────
    qr = Ronda.query.filter(Ronda.edot_id.in_(edot_ids))
    if desde:
        qr = qr.filter(Ronda.data_inicio >= desde)
    if ate:
        qr = qr.filter(Ronda.data_inicio <= ate)
    rondas_periodo = qr.count()
    total_leitos = (
        qr.with_entities(func.sum(Ronda.leitos_visitados)).scalar() or 0
    )

    # Situação atual dos pacientes ativos cadastrados no período.
    qs = (
        db.session.query(Paciente.status, func.count(Paciente.id))
        .filter(Paciente.edot_id.in_(edot_ids), Paciente.arquivado == False)  # noqa: E712
    )
    if desde:
        qs = qs.filter(Paciente.created_at >= desde)
    if ate:
        qs = qs.filter(Paciente.created_at <= ate)
    por_status = qs.group_by(Paciente.status).all()

    return jsonify(
        periodo_dias=dias,
        # Clínicos — captação de órgãos
        possiveis_doadores=possiveis_doadores,
        notificacoes_me=notificacoes_me,
        me_com_doacao=me_com_doacao,
        total_pcr=total_pcr,
        total_cim=total_cim,
        total_naf=total_naf,
        taxa_efetivacao=_taxa(me_com_doacao, notificacoes_me),
        taxa_pcr=_taxa(total_pcr, notificacoes_me),
        taxa_cim=_taxa(total_cim, notificacoes_me),
        taxa_naf=_taxa(total_naf, notificacoes_me),
        nao_efetivados_me=max(notificacoes_me - me_com_doacao, 0),
        # Tecidos
        total_entrevistas=total_entrevistas,
        autorizacoes_btoh=autorizacoes_btoh,
        taxa_btoh=_taxa(autorizacoes_btoh, total_entrevistas),
        nao_efetivados_tecidos=nao_efetivados_tecidos,
        # Operacional
        rondas_no_periodo=rondas_periodo,
        total_leitos_visitados=int(total_leitos),
        pacientes_por_status={s: c for s, c in por_status},
    ), 200


@stats_bp.route('/edots', methods=['GET'])
@jwt_required()
def stats_por_edot():
    """Comparativo de estatísticas entre EDOTs (opo, cet_admin)."""
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo'):
        return jsonify(erro='Sem permissão'), 403

    edot_ids = _edot_ids_for_claims(claims)

    resultado = []
    for edot_id in edot_ids:
        edot = EDOT.query.get(edot_id)
        if not edot:
            continue
        ativos   = Paciente.query.filter_by(edot_id=edot_id, arquivado=False).count()
        doadores = contar_pacientes_status([edot_id], 'me_com_doacao')
        rondas   = Ronda.query.filter_by(edot_id=edot_id).count()
        leitos   = (
            db.session.query(func.sum(Ronda.leitos_visitados))
            .filter(Ronda.edot_id == edot_id)
            .scalar() or 0
        )
        resultado.append(dict(
            edot=edot.to_dict(),
            pacientes_ativos=ativos,
            doadores_confirmados=doadores,
            total_rondas=rondas,
            total_leitos=int(leitos),
        ))

    return jsonify(edots=resultado), 200
