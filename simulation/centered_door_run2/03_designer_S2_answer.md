<tests>
[
{"case": "square with a diagonal, all lengths 2: two edges of the same length are removed, 2+2", "facts": "nodes(4). wedge(0,1,2). wedge(1,2,2). wedge(2,3,2). wedge(3,0,2). wedge(0,2,2).", "answers": ["removable(4)"]},
{"case": "two parallel edges and a zero-length edge: the longer parallel edge is removed", "facts": "nodes(3). wedge(0,1,3). wedge(0,1,5). wedge(1,2,0).", "answers": ["removable(5)"]},
{"case": "the graph is a tree: nothing can be removed", "facts": "nodes(3). wedge(0,1,7). wedge(2,1,1).", "answers": ["removable(0)"]}
]
</tests>
