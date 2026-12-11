"""Validação de entrada das rotas.

Cada helper levanta ErroValidacao (tratado em app.py como HTTP 400 com
{"erro": ...}) em vez de deixar um tipo inesperado virar exceção e HTTP 500.
Regras gerais:
- texto: precisa ser string; espaços nas pontas e caracteres de controle
  (exceto quebra de linha e tab) são removidos; tamanho máximo = coluna do banco.
- inteiro: int de verdade (bool e string são recusados), dentro do intervalo
  do INTEGER do Postgres, salvo limites mais estreitos.
- datas: string ISO (AAAA-MM-DD / AAAA-MM-DDTHH:MM); inválida é erro, não nulo.
"""
import math
import re
from datetime import date, datetime

from flask import request

INT_MAX = 2_147_483_647  # INTEGER do Postgres
_CONTROLE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_EMAIL = re.compile(r'^[^@\s]+@[^@\s]+$')


class ErroValidacao(Exception):
    def __init__(self, mensagem, status=400):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = status


def corpo_json():
    """Corpo da requisição como dict; qualquer outra coisa é 400."""
    data = request.get_json(silent=True)
    if data is None:
        if request.get_data(cache=True):
            raise ErroValidacao('Corpo da requisição não é um JSON válido')
        return {}
    if not isinstance(data, dict):
        raise ErroValidacao('Corpo da requisição deve ser um objeto JSON')
    return data


def texto(data, campo, max_len, obrig=False, rotulo=None):
    """String limpa ou None (ausente, null ou vazia)."""
    nome = rotulo or campo
    valor = data.get(campo)
    if valor is None:
        if obrig:
            raise ErroValidacao(f'{nome} é obrigatório')
        return None
    if not isinstance(valor, str):
        raise ErroValidacao(f'{nome} deve ser texto')
    # Caracteres de controle (ex.: NUL, que o Postgres recusa) são descartados.
    valor = _CONTROLE.sub('', valor).strip()
    if not valor:
        if obrig:
            raise ErroValidacao(f'{nome} é obrigatório')
        return None
    if len(valor) > max_len:
        raise ErroValidacao(f'{nome} deve ter no máximo {max_len} caracteres')
    return valor


def email(data, campo='email', obrig=True):
    valor = texto(data, campo, 120, obrig=obrig)
    if valor is not None:
        valor = valor.lower()
        if not _EMAIL.match(valor):
            raise ErroValidacao('email inválido')
    return valor


def inteiro(data, campo, obrig=False, minimo=None, maximo=INT_MAX, rotulo=None):
    nome = rotulo or campo
    valor = data.get(campo)
    if valor is None:
        if obrig:
            raise ErroValidacao(f'{nome} é obrigatório')
        return None
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErroValidacao(f'{nome} deve ser um número inteiro')
    if minimo is not None and valor < minimo:
        raise ErroValidacao(f'{nome} deve ser maior ou igual a {minimo}')
    if maximo is not None and valor > maximo:
        raise ErroValidacao(f'{nome} deve ser menor ou igual a {maximo}')
    return valor


def numero(data, campo, minimo=None, maximo=None, rotulo=None):
    """Número (int ou float, finito) ou None."""
    nome = rotulo or campo
    valor = data.get(campo)
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ErroValidacao(f'{nome} deve ser numérico')
    if (minimo is not None and valor < minimo) or (maximo is not None and valor > maximo):
        raise ErroValidacao(f'{nome} fora do intervalo permitido ({minimo} a {maximo})')
    return float(valor)


def booleano(data, campo, padrao=False):
    valor = data.get(campo, padrao)
    if valor is None:
        return padrao
    if not isinstance(valor, bool):
        raise ErroValidacao(f'{campo} deve ser true ou false')
    return valor


def data_iso(data, campo, permitir_futuro=True, rotulo=None):
    nome = rotulo or campo
    valor = data.get(campo)
    if valor is None or valor == '':
        return None
    if not isinstance(valor, str):
        raise ErroValidacao(f'{nome} deve ser uma data no formato AAAA-MM-DD')
    try:
        d = date.fromisoformat(valor.strip()[:10])
    except ValueError:
        raise ErroValidacao(f'{nome} inválida: use o formato AAAA-MM-DD')
    if not permitir_futuro and d > date.today():
        raise ErroValidacao(f'{nome} não pode estar no futuro')
    return d


def data_hora_iso(data, campo, permitir_futuro=True, rotulo=None):
    nome = rotulo or campo
    valor = data.get(campo)
    if valor is None or valor == '':
        return None
    if not isinstance(valor, str):
        raise ErroValidacao(f'{nome} deve ser data/hora no formato AAAA-MM-DDTHH:MM')
    s = valor.strip()
    if s.endswith('Z'):
        s = s[:-1]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        raise ErroValidacao(f'{nome} inválida: use o formato AAAA-MM-DDTHH:MM')
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    if dt.year < 1900:
        raise ErroValidacao(f'{nome} fora do intervalo permitido')
    if not permitir_futuro and dt.date() > date.today():
        raise ErroValidacao(f'{nome} não pode estar no futuro')
    return dt


def param_int(nome, padrao=None, minimo=None, maximo=INT_MAX):
    """Parâmetro inteiro da query string. Ausente/vazio → padrão; inválido → 400."""
    bruto = request.args.get(nome)
    if bruto is None or bruto.strip() == '':
        return padrao
    try:
        valor = int(bruto)
    except ValueError:
        raise ErroValidacao(f'Parâmetro {nome} deve ser um número inteiro')
    if minimo is not None and valor < minimo:
        raise ErroValidacao(f'Parâmetro {nome} deve ser maior ou igual a {minimo}')
    if maximo is not None and valor > maximo:
        raise ErroValidacao(f'Parâmetro {nome} deve ser menor ou igual a {maximo}')
    return valor


def param_texto(nome, max_len=200):
    """Parâmetro de texto da query string, sem caracteres de controle."""
    valor = _CONTROLE.sub('', request.args.get(nome) or '').strip()
    return valor[:max_len]
