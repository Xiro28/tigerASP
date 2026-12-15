---
input: [exam/1, slot/1, shares/2, unavailable/2]
output: [at/2]
---
# Exam timetabling

Give every exam (`exam/1`) one slot (`slot/1`, consecutive integers): `at(E,S)` says that exam `E` is in slot `S`.
An exam cannot be in a slot where its teacher is unavailable (`unavailable(E,S)`). Two exams that share a student
(`shares(A,B)`, each pair listed once) cannot be in the same slot.

Among those timetables, find one where as few pairs of exams sharing a student as possible are in consecutive
slots: each such pair costs 1.
