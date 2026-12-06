<tests>
[
{"case": "the budget equals the distance of a candidate: it is picked; the other candidate is too far", "facts": "candidate(1). candidate(2). dist(0,5). dist(1,10). dist(2,3). budget(3).", "answers": ["pick(2)"]},
{"case": "only a non-candidate is within the budget: -1", "facts": "candidate(1). dist(0,0). dist(1,8). budget(7).", "answers": ["pick(-1)"]},
{"case": "distance 0 and budget 0", "facts": "candidate(0). dist(0,0). dist(1,4). budget(0).", "answers": ["pick(0)"]}
]
</tests>
