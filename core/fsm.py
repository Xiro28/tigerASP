"""A finite state machine: a copy of the user's fsm.py, with two changes so that a state can choose where to go.

- The action of a state returns the name of the next state (None, or no action: the machine stops there).
- Each state lists the states it may go to (to); a move elsewhere is refused (ValueError).

    fsm = FSM().add_states([State("WRITE", write, to=("FIX", "DONE")), State("FIX", fix, to=("FIX", "DONE")), State("DONE")])
    end = fsm.run("WRITE")  # the name of the state it stopped in
"""

from collections.abc import Callable, Iterable


class State:
    def __init__(self, name: str, action: Callable[[], str | None] | None = None, to: Iterable[str] = ()):
        self.name = name
        self.action = action
        self.to = tuple(to)  # the states it may go to

    def __call__(self) -> str | None:
        """Run the action: the name of the next state (None: stop here)."""
        return self.action() if self.action else None


class FSM:
    def __init__(self, on_move: Callable[[str, str], None] | None = None):
        self.states: dict[str, State] = {}
        self.current_state: State | None = None
        self.on_move = on_move  # called with (from, to) at every move

    def add_state(self, state: State) -> "FSM":
        self.states[state.name] = state
        if self.current_state is None:
            self.current_state = state
        return self

    def add_states(self, states: Iterable[State]) -> "FSM":
        for state in states:
            self.add_state(state)
        return self

    def __call__(self, start: str | None = None):
        """Run from start (default: the first state added), yielding every state entered, until one stops."""
        if start:
            self.current_state = self.states[start]
        while self.current_state:
            state = self.current_state
            yield state
            following = state()
            if following is None:
                return
            if following not in state.to:
                raise ValueError(f"{state.name} cannot go to {following} (only to {', '.join(state.to) or 'nothing'})")
            if self.on_move:
                self.on_move(state.name, following)
            self.current_state = self.states[following]

    def run(self, start: str | None = None) -> str:
        """Run until a state stops; its name."""
        last = None
        for last in self(start):
            pass
        return last.name if last else ""
