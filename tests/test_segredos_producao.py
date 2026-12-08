"""create_app('production') recusa chaves ausentes ou padrão (PR #6)."""
import pytest

from app import _SEGREDOS_PADRAO, _exigir_segredos


class _App:
    def __init__(self, **cfg):
        self.config = cfg


@pytest.mark.parametrize('cfg, faltando', [
    ({}, 'SECRET_KEY'),
    ({'SECRET_KEY': 'x' * 40}, 'JWT_SECRET_KEY'),
    ({'SECRET_KEY': '', 'JWT_SECRET_KEY': 'y' * 40}, 'SECRET_KEY'),
    ({'SECRET_KEY': 'x' * 40, 'JWT_SECRET_KEY': _SEGREDOS_PADRAO['JWT_SECRET_KEY']}, 'JWT_SECRET_KEY'),
    ({'SECRET_KEY': _SEGREDOS_PADRAO['SECRET_KEY'], 'JWT_SECRET_KEY': 'y' * 40}, 'SECRET_KEY'),
])
def test_recusa_segredo_ausente_ou_padrao(cfg, faltando):
    with pytest.raises(RuntimeError, match=faltando):
        _exigir_segredos(_App(**cfg))


def test_aceita_segredos_definidos():
    _exigir_segredos(_App(SECRET_KEY='x' * 40, JWT_SECRET_KEY='y' * 40))
