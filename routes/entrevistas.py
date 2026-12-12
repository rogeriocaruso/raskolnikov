from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required, get_jwt
from models import db, EntrevistaFamiliar, EDOT, RESULTADO_ENTREVISTA
from datetime import datetime, timedelta
from routes import validacao as v

entrevistas_bp = Blueprint('entrevistas', __name__)

PERFIS_ESCRITA = ('edot_coord', 'edot_membro')


def _claims():
    return get_jwt()


def _check_acesso(claims, edot_id):
    perfil = claims.get('perfil')
    if perfil == 'cet_admin':
        return True
    if perfil == 'opo':
        edot = EDOT.query.get(edot_id)
        return edot and edot.opo_id == claims.get('opo_id')
    return claims.get('edot_id') == edot_id


TEXTO_LONGO = 5000


def _campo(dados, campo):
    """Valida um campo simples da entrevista (tipo, tamanho, faixa)."""
    if campo == 'iniciais':
        valor = v.texto(dados, 'iniciais', 20, obrig=True)
        return valor.upper()
    if campo == 'prontuario':
        return v.texto(dados, 'prontuario', 50, obrig=True)
    if campo == 'idade':
        return v.inteiro(dados, 'idade', minimo=0, maximo=130)
    if campo == 'diagnostico':
        return v.texto(dados, 'diagnostico', 200)
    if campo == 'local_obito':
        return v.texto(dados, 'local_obito', 150, rotulo='local do óbito')
    if campo == 'tecidos':
        return v.texto(dados, 'tecidos', 100)
    if campo in ('observacoes', 'cim_motivo'):
        return v.texto(dados, campo, TEXTO_LONGO)
    if campo == 'data_obito':
        return v.data_hora_iso(dados, 'data_obito', permitir_futuro=False, rotulo='data do óbito')
    if campo == 'data_entrevista':
        return v.data_hora_iso(dados, 'data_entrevista', permitir_futuro=False,
                               rotulo='data da entrevista')
    raise ValueError(campo)


def _checar_datas(data_obito, data_entrevista):
    if data_obito and data_entrevista and data_entrevista < data_obito:
        raise v.ErroValidacao('A data da entrevista não pode ser anterior ao óbito')


# ── Listagem ────────────────────────────────────────────────────────────────
@entrevistas_bp.route('/', methods=['GET'])
@jwt_required()
def listar():
    claims  = _claims()
    perfil  = claims.get('perfil')
    page    = v.param_int('page', 1, minimo=1, maximo=100000)
    per_page = min(max(v.param_int('per_page', 20), 1), 100)
    resultado = v.param_texto('resultado', 20)
    arquivado = request.args.get('arquivado', 'false').lower() == 'true'
    search  = v.param_texto('search')

    from routes.report_utils import resolver_edot_ids, resolver_periodo

    opo_id  = v.param_int('opo_id')
    edot_id = v.param_int('edot_id')
    edot_ids = resolver_edot_ids(claims, opo_id=opo_id, edot_id=edot_id)
    if not edot_ids:
        edot_ids = [-1]

    q = EntrevistaFamiliar.query.filter_by(arquivado=arquivado)
    q = q.filter(EntrevistaFamiliar.edot_id.in_(edot_ids))

    desde, ate, _ = resolver_periodo(request.args)
    if desde:
        q = q.filter(EntrevistaFamiliar.created_at >= desde)
    if ate:
        q = q.filter(EntrevistaFamiliar.created_at <= ate)

    if resultado:
        q = q.filter_by(resultado=resultado)
    if search:
        like = f'%{search}%'
        q = q.filter(
            db.or_(
                EntrevistaFamiliar.iniciais.ilike(like),
                EntrevistaFamiliar.prontuario.ilike(like),
            )
        )

    q = q.order_by(EntrevistaFamiliar.created_at.desc())
    pag = q.paginate(page=page, per_page=per_page, error_out=False)

    return jsonify(
        entrevistas=[e.to_dict() for e in pag.items],
        total=pag.total,
        page=pag.page,
        pages=pag.pages,
        per_page=per_page,
    ), 200


# ── Criar ───────────────────────────────────────────────────────────────────
@entrevistas_bp.route('/', methods=['POST'])
@jwt_required()
def criar():
    claims = _claims()
    if claims.get('perfil') not in PERFIS_ESCRITA:
        return jsonify(erro='Sem permissão para registrar entrevistas'), 403

    dados = v.corpo_json()
    obrig = ('iniciais', 'prontuario', 'edot_id')
    falt  = [c for c in obrig if dados.get(c) in (None, '')]
    if falt:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(falt)}'), 400
    edot_id = v.inteiro(dados, 'edot_id', obrig=True, minimo=1)
    if not _check_acesso(claims, edot_id):
        return jsonify(erro='Sem acesso a este EDOT'), 403

    campos = {c: _campo(dados, c) for c in
              ('iniciais', 'prontuario', 'idade', 'diagnostico', 'local_obito',
               'observacoes', 'data_obito')}

    cim_absoluta = v.booleano(dados, 'cim_absoluta')
    cim_motivo = _campo(dados, 'cim_motivo')
    if cim_absoluta:
        # CIM absoluta encerra o processo: sem entrevista familiar.
        if not cim_motivo:
            return jsonify(erro='Informe o motivo da CIM absoluta'), 400
        resultado = 'cim'
        data_entrevista = None
        tecidos = None
    else:
        resultado = dados.get('resultado')
        if resultado not in ('autorizacao', 'naf'):
            return jsonify(erro='resultado inválido: use autorizacao ou naf'), 400
        cim_motivo = None
        data_entrevista = _campo(dados, 'data_entrevista')
        tecidos = _campo(dados, 'tecidos')
    _checar_datas(campos['data_obito'], data_entrevista)

    e = EntrevistaFamiliar(
        edot_id=edot_id,
        data_entrevista=data_entrevista,
        resultado=resultado,
        cim_absoluta=cim_absoluta,
        cim_motivo=cim_motivo,
        tecidos=tecidos,
        created_by=claims.get('user_id'),
        **campos,
    )
    db.session.add(e)
    db.session.commit()
    return jsonify(entrevista=e.to_dict()), 201


# ── Detalhe ─────────────────────────────────────────────────────────────────
@entrevistas_bp.route('/<int:eid>', methods=['GET'])
@jwt_required()
def detalhe(eid):
    claims = _claims()
    e = EntrevistaFamiliar.query.get_or_404(eid)
    if not _check_acesso(claims, e.edot_id):
        return jsonify(erro='Sem acesso'), 403
    return jsonify(entrevista=e.to_dict()), 200


# ── Atualizar ───────────────────────────────────────────────────────────────
@entrevistas_bp.route('/<int:eid>', methods=['PUT'])
@jwt_required()
def atualizar(eid):
    claims = _claims()
    if claims.get('perfil') not in PERFIS_ESCRITA:
        return jsonify(erro='Sem permissão'), 403
    e = EntrevistaFamiliar.query.get_or_404(eid)
    if not _check_acesso(claims, e.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if e.arquivado:
        return jsonify(erro='Registro arquivado não pode ser editado'), 409

    dados = v.corpo_json()
    for campo in ('iniciais', 'prontuario', 'idade', 'diagnostico', 'local_obito',
                  'observacoes', 'data_obito'):
        if campo in dados:
            setattr(e, campo, _campo(dados, campo))

    # CIM absoluta / resultado / entrevista
    if 'cim_absoluta' in dados:
        cim_absoluta = v.booleano(dados, 'cim_absoluta')
        e.cim_absoluta = cim_absoluta
        if cim_absoluta:
            cim_motivo = _campo(dados, 'cim_motivo')
            if not cim_motivo:
                return jsonify(erro='Informe o motivo da CIM absoluta'), 400
            e.cim_motivo = cim_motivo
            e.resultado = 'cim'
            e.data_entrevista = None
            e.tecidos = None
        else:
            e.cim_motivo = None
            resultado = dados.get('resultado')
            if resultado not in ('autorizacao', 'naf'):
                return jsonify(erro='resultado inválido: use autorizacao ou naf'), 400
            e.resultado = resultado
            if 'data_entrevista' in dados:
                e.data_entrevista = _campo(dados, 'data_entrevista')
            if 'tecidos' in dados:
                e.tecidos = _campo(dados, 'tecidos')
    else:
        # Payloads sem a etapa de CIM: só autorizacao/naf. 'cim' exige
        # cim_absoluta=true e motivo, como no POST.
        if 'resultado' in dados:
            if dados['resultado'] == 'cim' and not e.cim_absoluta:
                return jsonify(erro='Para registrar CIM, envie cim_absoluta=true e cim_motivo'), 400
            if dados['resultado'] not in RESULTADO_ENTREVISTA:
                return jsonify(erro='resultado inválido'), 400
            if dados['resultado'] != 'cim' and e.cim_absoluta:
                return jsonify(erro='Entrevista com CIM absoluta: envie cim_absoluta=false para mudar o resultado'), 400
            e.resultado = dados['resultado']
        if 'data_entrevista' in dados:
            e.data_entrevista = _campo(dados, 'data_entrevista')
        if 'tecidos' in dados:
            e.tecidos = _campo(dados, 'tecidos')
    _checar_datas(e.data_obito, e.data_entrevista)

    e.updated_by = claims.get('user_id')
    e.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify(entrevista=e.to_dict()), 200


# ── Arquivar ─────────────────────────────────────────────────────────────────
@entrevistas_bp.route('/<int:eid>/arquivar', methods=['POST'])
@jwt_required()
def arquivar(eid):
    claims = _claims()
    if claims.get('perfil') not in PERFIS_ESCRITA:
        return jsonify(erro='Sem permissão'), 403
    e = EntrevistaFamiliar.query.get_or_404(eid)
    if not _check_acesso(claims, e.edot_id):
        return jsonify(erro='Sem acesso'), 403
    if e.arquivado:
        return jsonify(erro='Já arquivado'), 409

    e.arquivado  = True
    e.updated_by = claims.get('user_id')
    e.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify(mensagem='Arquivado com sucesso'), 200


# ── Estatísticas ─────────────────────────────────────────────────────────────
@entrevistas_bp.route('/stats', methods=['GET'])
@jwt_required()
def stats():
    claims  = _claims()
    perfil  = claims.get('perfil')
    dias    = v.param_int('dias', 30, minimo=1, maximo=36500)
    desde   = datetime.utcnow() - timedelta(days=dias)

    q = EntrevistaFamiliar.query.filter(EntrevistaFamiliar.created_at >= desde)

    if perfil in ('edot_coord', 'edot_membro'):
        q = q.filter_by(edot_id=claims.get('edot_id'))
    elif perfil == 'opo':
        edot_ids = [e.id for e in EDOT.query.filter_by(opo_id=claims.get('opo_id')).all()]
        q = q.filter(EntrevistaFamiliar.edot_id.in_(edot_ids))

    todas       = q.all()
    total       = len(todas)
    autorizacoes = sum(1 for e in todas if e.resultado == 'autorizacao')
    nafs        = sum(1 for e in todas if e.resultado == 'naf')

    return jsonify(
        total=total,
        autorizacoes=autorizacoes,
        nafs=nafs,
        dias=dias,
    ), 200
