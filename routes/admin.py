from flask import Blueprint, jsonify
from flask_jwt_extended import jwt_required, get_jwt

from models import db, Usuario, OPO, EDOT, Setor, PERFIS
from routes import validacao as v

SENHA_MIN = 6  # mesmo mínimo de /auth/alterar-senha e da tela


def _senha(data, obrig=True):
    senha = data.get('senha')
    if senha is None or senha == '':
        if obrig:
            raise v.ErroValidacao('senha é obrigatória')
        return None
    if not isinstance(senha, str):
        raise v.ErroValidacao('senha deve ser texto')
    if len(senha) < SENHA_MIN:
        raise v.ErroValidacao(f'senha deve ter no mínimo {SENHA_MIN} caracteres')
    if len(senha) > 200:
        raise v.ErroValidacao('senha muito longa')
    return senha


def _edot_existente(edot_id):
    if edot_id is None:
        return None
    edot = db.session.get(EDOT, edot_id)
    if not edot:
        raise v.ErroValidacao('EDOT não encontrada')
    return edot


def _opo_existente(opo_id):
    if opo_id is None:
        return None
    if not db.session.get(OPO, opo_id):
        raise v.ErroValidacao('OPO não encontrada')
    return opo_id


def _checar_vinculo(perfil, edot_id, opo_id):
    """Perfil de EDOT precisa de EDOT; perfil OPO precisa de OPO."""
    if perfil in PERFIS_EDOT and not edot_id:
        raise v.ErroValidacao('Coordenador/membro de EDOT precisa de edot_id')
    if perfil == 'opo' and not opo_id:
        raise v.ErroValidacao('Usuário OPO precisa de opo_id')

admin_bp = Blueprint('admin', __name__)


def _get_claims():
    return get_jwt()


def _require_admin(claims):
    return claims.get('perfil') == 'cet_admin'


def _require_coord_or_above(claims):
    return claims.get('perfil') in ('cet_admin', 'edot_coord', 'opo')


PERFIS_EDOT = ('edot_coord', 'edot_membro')


def _erro_escopo_usuario(claims, usuario):
    """Quem pode alterar/desativar `usuario`. Retorna None se pode, ou a resposta 403.

    - cet_admin: qualquer usuário.
    - opo: só coordenadores/membros de EDOTs da própria OPO.
    - edot_coord: só coordenadores/membros da própria EDOT.
    Nenhum perfil abaixo de cet_admin mexe em cet_admin ou opo.
    """
    perfil = claims.get('perfil')
    if perfil == 'cet_admin':
        return None
    if usuario.perfil not in PERFIS_EDOT:
        return jsonify(erro='Sem permissão para alterar este usuário'), 403
    if perfil == 'opo':
        edot = db.session.get(EDOT, usuario.edot_id) if usuario.edot_id else None
        if not edot or edot.opo_id != claims.get('opo_id'):
            return jsonify(erro='Usuário não pertence a uma EDOT da sua OPO'), 403
        return None
    if perfil == 'edot_coord':
        if not usuario.edot_id or usuario.edot_id != claims.get('edot_id'):
            return jsonify(erro='Usuário não pertence à sua EDOT'), 403
        return None
    return jsonify(erro='Sem permissão'), 403


# ── Usuários ──────────────────────────────────────────────────────────────────

@admin_bp.route('/usuarios', methods=['GET'])
@jwt_required()
def listar_usuarios():
    claims = _get_claims()
    perfil = claims.get('perfil')

    query = Usuario.query
    if perfil == 'edot_coord':
        query = query.filter_by(edot_id=claims.get('edot_id'))
    elif perfil == 'opo':
        edot_ids = [e.id for e in EDOT.query.filter_by(opo_id=claims.get('opo_id')).all()]
        query = query.filter(Usuario.edot_id.in_(edot_ids))
    elif perfil not in ('cet_admin',):
        return jsonify(erro='Sem permissão'), 403

    usuarios = query.order_by(Usuario.nome).all()
    return jsonify(usuarios=[u.to_dict() for u in usuarios]), 200


@admin_bp.route('/usuarios', methods=['POST'])
@jwt_required()
def criar_usuario():
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo', 'edot_coord'):
        return jsonify(erro='Sem permissão'), 403

    data = v.corpo_json()
    required = ('nome', 'email', 'senha', 'perfil')
    missing = [f for f in required if data.get(f) in (None, '')]
    if missing:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(missing)}'), 400

    if not isinstance(data['perfil'], str) or data['perfil'] not in PERFIS:
        return jsonify(erro=f'Perfil inválido. Opções: {", ".join(PERFIS)}'), 400

    nome = v.texto(data, 'nome', 120, obrig=True)
    email = v.email(data)
    senha = _senha(data)
    data['edot_id'] = v.inteiro(data, 'edot_id', minimo=1)
    data['opo_id'] = v.inteiro(data, 'opo_id', minimo=1)

    if Usuario.query.filter_by(email=email).first():
        return jsonify(erro='Email já cadastrado'), 409

    # edot_coord só pode criar membros/coordenadores da sua EDOT
    if perfil == 'edot_coord':
        if data['perfil'] not in ('edot_membro', 'edot_coord'):
            return jsonify(erro='Você só pode criar membros ou coordenadores'), 403
        data['edot_id'] = claims.get('edot_id')
        edot = db.session.get(EDOT, data['edot_id']) if data['edot_id'] else None
        data['opo_id'] = edot.opo_id if edot else None

    # opo só pode criar edot_coord/edot_membro de EDOTs da sua OPO
    if perfil == 'opo':
        if data['perfil'] not in ('edot_membro', 'edot_coord'):
            return jsonify(erro='OPO só pode criar coordenadores e membros de EDOT'), 403
        edot = EDOT.query.get(data.get('edot_id'))
        if not edot or edot.opo_id != claims.get('opo_id'):
            return jsonify(erro='EDOT não pertence à sua OPO'), 403
        data['opo_id'] = edot.opo_id

    edot = _edot_existente(data.get('edot_id'))
    _opo_existente(data.get('opo_id'))
    if edot and not data.get('opo_id'):
        data['opo_id'] = edot.opo_id
    _checar_vinculo(data['perfil'], data.get('edot_id'), data.get('opo_id'))

    usuario = Usuario(
        nome=nome,
        email=email,
        perfil=data['perfil'],
        edot_id=data.get('edot_id'),
        opo_id=data.get('opo_id'),
    )
    usuario.set_senha(senha)
    db.session.add(usuario)
    db.session.commit()
    return jsonify(usuario=usuario.to_dict()), 201


@admin_bp.route('/usuarios/<int:usuario_id>', methods=['PUT'])
@jwt_required()
def atualizar_usuario(usuario_id):
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo', 'edot_coord'):
        return jsonify(erro='Sem permissão'), 403

    usuario = Usuario.query.get_or_404(usuario_id)
    erro = _erro_escopo_usuario(claims, usuario)
    if erro:
        return erro

    data = v.corpo_json()

    if 'nome' in data:
        usuario.nome = v.texto(data, 'nome', 120, obrig=True)
    if 'ativo' in data:
        ativo = v.booleano(data, 'ativo', padrao=usuario.ativo)
        if not ativo and usuario.id == claims.get('user_id'):
            return jsonify(erro='Você não pode desativar a si mesmo'), 400
        usuario.ativo = ativo
    senha = _senha(data, obrig=False)
    if senha:
        usuario.set_senha(senha)
    if 'perfil' in data and _require_admin(claims):
        if not isinstance(data['perfil'], str) or data['perfil'] not in PERFIS:
            return jsonify(erro='Perfil inválido'), 400
        usuario.perfil = data['perfil']
    if 'edot_id' in data and _require_admin(claims):
        usuario.edot_id = v.inteiro(data, 'edot_id', minimo=1)
        _edot_existente(usuario.edot_id)
    if 'opo_id' in data and _require_admin(claims):
        usuario.opo_id = _opo_existente(v.inteiro(data, 'opo_id', minimo=1))
    if _require_admin(claims) and ({'perfil', 'edot_id', 'opo_id'} & data.keys()):
        _checar_vinculo(usuario.perfil, usuario.edot_id, usuario.opo_id)

    db.session.commit()
    return jsonify(usuario=usuario.to_dict()), 200


@admin_bp.route('/usuarios/<int:usuario_id>/desativar', methods=['POST'])
@jwt_required()
def desativar_usuario(usuario_id):
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo', 'edot_coord'):
        return jsonify(erro='Sem permissão'), 403

    usuario = Usuario.query.get_or_404(usuario_id)
    erro = _erro_escopo_usuario(claims, usuario)
    if erro:
        return erro
    if usuario.id == claims.get('user_id'):
        return jsonify(erro='Você não pode desativar a si mesmo'), 400

    usuario.ativo = False
    db.session.commit()
    return jsonify(mensagem='Usuário desativado'), 200


# ── EDOTs ─────────────────────────────────────────────────────────────────────

@admin_bp.route('/edots', methods=['GET'])
@jwt_required()
def listar_edots():
    claims = _get_claims()
    perfil = claims.get('perfil')

    if perfil == 'cet_admin':
        edots = EDOT.query.order_by(EDOT.nome).all()
    elif perfil == 'opo':
        edots = EDOT.query.filter_by(opo_id=claims.get('opo_id')).order_by(EDOT.nome).all()
    else:
        edot = EDOT.query.get(claims.get('edot_id'))
        edots = [edot] if edot else []

    return jsonify(edots=[e.to_dict() for e in edots]), 200


@admin_bp.route('/edots', methods=['POST'])
@jwt_required()
def criar_edot():
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo'):
        return jsonify(erro='Sem permissão para criar EDOTs'), 403

    data = v.corpo_json()
    required = ('nome', 'sigla')
    missing = [f for f in required if data.get(f) in (None, '')]
    if missing:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(missing)}'), 400
    nome = v.texto(data, 'nome', 120, obrig=True)
    sigla = v.texto(data, 'sigla', 20, obrig=True).upper()
    hospital_nome = v.texto(data, 'hospital_nome', 200) or nome

    # opo só pode criar EDOTs na sua própria OPO
    if perfil == 'opo':
        opo_id = claims.get('opo_id')
    else:
        opo_id = v.inteiro(data, 'opo_id', minimo=1)
        if not opo_id:
            return jsonify(erro='opo_id obrigatório'), 400
        _opo_existente(opo_id)

    edot = EDOT(
        nome=nome,
        sigla=sigla,
        hospital_nome=hospital_nome,
        opo_id=opo_id,
    )
    db.session.add(edot)
    db.session.commit()
    return jsonify(edot=edot.to_dict()), 201


# ── OPOs ──────────────────────────────────────────────────────────────────────

@admin_bp.route('/opos', methods=['GET'])
@jwt_required()
def listar_opos():
    claims = _get_claims()
    if claims.get('perfil') not in ('cet_admin', 'opo'):
        return jsonify(erro='Sem permissão'), 403

    opos = OPO.query.order_by(OPO.nome).all()
    return jsonify(opos=[o.to_dict() for o in opos]), 200


# ── Setores ───────────────────────────────────────────────────────────────────

@admin_bp.route('/setores', methods=['GET'])
@jwt_required()
def listar_setores():
    claims = _get_claims()
    perfil = claims.get('perfil')
    edot_id = v.param_int('edot_id') or claims.get('edot_id')
    # Só lista setores de EDOTs dentro do escopo do perfil
    if perfil in PERFIS_EDOT and edot_id != claims.get('edot_id'):
        return jsonify(erro='Sem acesso a esta EDOT'), 403
    if perfil == 'opo' and edot_id:
        edot = db.session.get(EDOT, edot_id)
        if not edot or edot.opo_id != claims.get('opo_id'):
            return jsonify(erro='Sem acesso a esta EDOT'), 403
    setores = Setor.query.filter_by(edot_id=edot_id, ativo=True).order_by(Setor.nome).all()
    return jsonify(setores=[s.to_dict() for s in setores]), 200


@admin_bp.route('/setores', methods=['POST'])
@jwt_required()
def criar_setor():
    claims = _get_claims()
    perfil = claims.get('perfil')
    if perfil not in ('cet_admin', 'opo', 'edot_coord'):
        return jsonify(erro='Sem permissão'), 403

    data = v.corpo_json()
    required = ('nome', 'edot_id')
    missing = [f for f in required if data.get(f) in (None, '')]
    if missing:
        return jsonify(erro=f'Campos obrigatórios: {", ".join(missing)}'), 400
    nome = v.texto(data, 'nome', 100, obrig=True)
    descricao = v.texto(data, 'descricao', 5000)
    edot_id = v.inteiro(data, 'edot_id', obrig=True, minimo=1)
    edot = _edot_existente(edot_id)

    # opo só cria setores em EDOTs da sua OPO; coordenador só na própria EDOT
    if perfil == 'opo' and edot.opo_id != claims.get('opo_id'):
        return jsonify(erro='EDOT não pertence à sua OPO'), 403
    if perfil == 'edot_coord' and edot_id != claims.get('edot_id'):
        return jsonify(erro='Você só pode criar setores na sua EDOT'), 403

    setor = Setor(
        nome=nome,
        descricao=descricao,
        edot_id=edot_id,
    )
    db.session.add(setor)
    db.session.commit()
    return jsonify(setor=setor.to_dict()), 201
