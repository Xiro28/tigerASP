"""The state machine (core/fsm.py)."""

import pytest

from core.fsm import FSM, State


def test_each_action_names_the_next_state_and_the_machine_stops_where_none_follows():
    tries, moves = iter(["FIX", "DONE"]), []
    fsm = FSM(on_move=lambda a, b: moves.append(f"{a}>{b}")).add_states(
        [State("WRITE", lambda: next(tries), ("FIX", "DONE")), State("FIX", lambda: next(tries), ("FIX", "DONE")), State("DONE")])
    assert fsm.run() == "DONE" and moves == ["WRITE>FIX", "FIX>DONE"]


def test_a_move_the_state_does_not_list_is_refused():
    fsm = FSM().add_states([State("PLAN", lambda: "DONE", ("WRITE",)), State("WRITE"), State("DONE")])
    with pytest.raises(ValueError, match="PLAN cannot go to DONE"):
        fsm.run("PLAN")
