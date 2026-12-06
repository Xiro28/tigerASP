Decomposer reasoning (kept short, as its prompt asks; not part of the answer the pipeline reads):

- Pieces: the central chips of the exit tree; the cable length from the entrance network; the chip that opens.
- The entrance condition "every chip that was central remains central": removing wires only splits further the pieces
  left when a chip is removed (each piece of the graph without a wire is inside a piece of the graph with it), so a
  chip central before stays central as long as the network stays connected. The condition holds on its own; the
  entrance subtask is "the most length removable keeping the graph connected", with the same scope.
- Sizes: up to 100000 chips and 200000 wires: said in the descriptions (value ranges), the writers decide how.
- Searches: the library has "spanning tree of undirected graph" (a guess, no lengths) and no centroid / threshold
  template: no template named (a guess of a spanning tree over 200000 wires does not fit the size).
- The problem text gives no example: <example> and <expected> left empty.
