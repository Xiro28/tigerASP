<tests>
[
{"case": "path of 4 nodes, edges in mixed directions: the two middle nodes are central", "facts": "nodes(4). edge(0,1). edge(2,1). edge(2,3).", "answers": ["central(1) central(2)"]},
{"case": "star of 5 around node 2: only the hub, a leaf leaves a piece of 4 > 3", "facts": "nodes(5). edge(0,2). edge(2,1). edge(3,2). edge(2,4).", "answers": ["central(2)"]},
{"case": "path of 5 nodes: ceil(5/2)=3, a piece of exactly 3 is allowed, so three nodes are central", "facts": "nodes(5). edge(0,1). edge(1,2). edge(3,2). edge(3,4).", "answers": ["central(1) central(2) central(3)"]}
]
</tests>
