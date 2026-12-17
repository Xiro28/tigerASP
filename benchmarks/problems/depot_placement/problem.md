# Depot placement

Towns are connected by two-way roads, each with a length. Choose the towns where depots open, so that:
- a depot opens only in a candidate town, which has an opening cost; the costs of the open depots add up to at most
  the budget;
- every customer town is within distance D of an open depot (a customer town with a depot is at distance 0 from it);
- any two open depots are more than S apart.

The distance between two towns is the length of a shortest route between them, along roads; two towns with no
route between them are farther apart than any number.

Input format (facts):
- town(T): T is a town.
- road(T1,T2,L): a road of length L (at least 1) between T1 and T2; each road is listed once, in one direction.
- candidate(T,K): a depot may open in town T, at cost K.
- customer(T): town T must be within distance D of an open depot.
- budget(B): the costs of the open depots add up to at most B.
- reach(D): the distance D of the customers.
- spread(S): two open depots are more than S apart.

Output format: depot(T) for every town T where a depot opens. If no choice satisfies the rules, there is no
solution.
