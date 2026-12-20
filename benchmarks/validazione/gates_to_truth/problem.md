# Gates to Truth

In this problem, we are given the layout of a Boolean circuit with unary and binary gates, yet we have to decide which logical operations the gates should perform.
For each unary gate, we have to choose between the identity function and negation, and between logical AND and OR for the binary gates.
A partial specification requires specific output values for some truth assignments of the input variables, while the output can be arbitrary for the remaining truth assignments.

Given the truth assignments of the specification, the circuit computes the value of every gate output: a gate takes the values of its inputs (input variables or outputs of other gates) and applies its operation.
For every truth assignment of the specification, the value computed for the result of the circuit must be the required one.


## Input Format (facts)

- `variable(X)`: `X` is an input variable of the circuit.
- `unary(G)`: `G` is a unary gate (one input).
- `binary(G)`: `G` is a binary gate (two inputs).
- `input(G,I,X)`: the `I`-th input of gate `G` (`I` is `1` for a unary gate, `1` or `2` for a binary gate) is `X`, an input variable or the output of another gate.
- `output(G,O)`: the output of gate `G` is named `O`.
- `result(O)`: the values computed by the circuit are read off from output `O`.
- `entry(K,X,V)`: in the `K`-th truth assignment of the specification, input variable `X` has value `V` (`0` or `1`). Every truth assignment gives a value to every input variable.
- `value(K,O,V)`: in the `K`-th truth assignment, the result `O` must have value `V` (`0` or `1`).


## Output Format

`function(G,F)`: one atom for every gate `G`, where `F` is its operation:

- for a unary gate, `F = 0` is the identity and `F = 1` is the negation;
- for a binary gate, `F = 0` is the logical AND and `F = 1` is the logical OR.

The instances have a unique solution.
