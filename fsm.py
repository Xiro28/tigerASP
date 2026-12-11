class State:
    def __init__(self, name, action=None):
        self.name = name
        self.action = action
        self.transition = None

    def add_transition(self, next_state):
        self.transition = next_state
        return self

    def __call__(self, *args, **kwds):
        if self.action:
            self.action(*args, **kwds)
        return self.transition

class FSM:
    def __init__(self):
        self.states = {}
        self.current_state = None

    def add_state(self, state):
        self.states[state.name] = state
        if self.current_state is None:
            self.current_state = state
        return self

    def add_states(self, states):
        for state in states:
            self.add_state(state)
        return self

    def __call__(self):
        if not self.current_state:
            print("FSM has no current state.")

        while self.current_state:
            self.current_state = self.current_state()
            yield self.current_state

        yield None



# Let's build a simple FSM for demonstration purposes
# def action_start():
#     print("Starting the FSM.")

# def action_process():
#     print("Processing input.")

# def action_end():
#     print("Ending the FSM.")

# fsm = FSM()
# state_start = State("start", action_start)
# state_process = State("process", action_process)
# state_end = State("end", action_end)

# state_start.add_transition(state_process)
# state_process.add_transition(state_end)

# fsm.add_states([state_start, state_process, state_end])

# for state in fsm():
#     pass