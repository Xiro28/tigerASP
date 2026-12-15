---
input: [exam/1, slot/1, shares/2, unavailable/2]
output: [at/2]
---
# A slot for every exam

Give every exam (`exam/1`) exactly one slot (`slot/1`): `at(E,S)`. An exam is never in a slot where its teacher is
unavailable (`unavailable(E,S)`), and two exams that share a student (`shares(A,B)`) are never in the same slot.
