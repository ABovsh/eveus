"""F059: a move of exactly the deadband publishes, whatever the float error."""
import pytest

from custom_components.eveus.utils import apply_deadband


@pytest.mark.parametrize("last", [x / 10 for x in range(0, 320)])
def test_a_move_of_exactly_two_tenths_publishes_from_every_tenth(last: float) -> None:
    assert apply_deadband(last, round(last + 0.2, 1), 0.2) == round(last + 0.2, 1)


@pytest.mark.parametrize("last", [x / 10 for x in range(1, 320)])
def test_a_move_of_one_tenth_is_held(last: float) -> None:
    assert apply_deadband(last, round(last + 0.1, 1), 0.2) == last
