# Validation set

18 problems that were never used while building tigerASP, for testing it on problems it has never seen. They come
from the LP/CP Programming Contest editions that the benchmark does not use (2020, 2023, 2024, 2025;
the test set, `benchmarks/test/`, has 2021, 2022 and 2026). Same layout as `benchmarks/test/`: `problem.md`, `meta.yaml`,
`instances/` (`example.lp`, `cK.lp`, and `cK.expected` or `cK.in`), and `convert.py`/`check.py` where a checker
scores them.

`tiger bench` runs them when they are named (`--problems aquarium,...`); with no `--problems` it runs the test set.

## Problems

| problem | source | instances | output | criterion | expected output |
|---|---|---|---|---|---|
| aquarium | LPCP 2020, 1 | 6 | `water/2` | official | unique solution, SHA-1 of the official output matched |
| stitches | LPCP 2020, 2 | 6 | `stitch/3` | official | unique solution, SHA-1 of the official output matched |
| tapa | LPCP 2020, 3 | 6 | `black/2` | official | unique solution, SHA-1 of the official output matched |
| masyu | LPCP 2020, 4 | 6 | `link/3` | official | unique solution, SHA-1 of the official output matched |
| shingoki | LPCP 2020, 5 | 6 | `link/3` | official | unique solution, SHA-1 of the official output matched |
| gates_to_truth | LPCP 2024, 1 | 5 | `function/2` | official | official solution (instance comments), unique |
| tile_them_all | LPCP 2024, 2 | 5 | `tile/4` | official | official solution (instance comments), unique |
| area_fifty_won | LPCP 2024, 3 | 5 | `area/4` | official | official solution (instance comments), unique |
| fence_for_fans | LPCP 2024, 4 (simple version) | 5 | `fence/4` | checker | optimum required: official optimal profits in `optimum.txt` |
| exercise_grid | LPCP 2023, 1 | 5 | `assign/3` | checker | any valid grid |
| nine_cells | LPCP 2023, 2 | 5 | `increments/4` | checker | any valid set of increments |
| street_builder | LPCP 2023, 3 | 5 | `road/3` | checker | any valid street |
| difference_game | LPCP 2023, 4 | 5 | `step/3` | checker | optimum required: `check.py` computes it by brute force |
| remote_lights | LPCP 2023, 5 | 5 | `move/5` | checker | any valid sequence (optimum not required) |
| discrete_tomography | LPCP 2025, 1 | 5 | `density/3` | checker | any valid slice |
| campus_fence | LPCP 2025, 2 | 5 | `fence/4` | checker | any valid fence |
| leaper_tours | LPCP 2025, 3 | 5 | `move/4` | checker | any valid tour |
| city_lifelines | LPCP 2025, 4 | 5 | `route/3` | checker | optimum required: maxima in `optimum.txt` |

The contest's checkers of 2023 and 2025 were a remote service, so every `check.py` (prints `OK`, as the one of
strawberry_vanilla) was written for this benchmark. In 2024 and in some 2023 and 2025 problems the example of the
statement is also the first instance.

## How they were checked

The reference encodings and the scripts named here are in `benchmarks/tools/validazione/`.

- The reference encodings (`reference/<problem>.lp`, kept out of the problem folders so that an
  agent given a folder never finds them) are correct on every instance when scored by `bench.load_problem` and
  `bench.score`, as `tiger bench` scores them (`score_reference.py`).
- 2020: every instance and the example have one answer set, and its contest output has the SHA-1 published in the
  contest README (`verify2020.py`).
- 2024: the answer set of the reference is the official solution (`verify2024.py`); the optimal
  profits of fence_for_fans are the official ones.
- Every `check.py` accepts the example output of the contest README (`readme_check.py`), and rejects
  200 broken answers (one atom removed or one number changed, 20 per problem) made from correct ones (`negative.py`).
- Where the optimum is required, `check.py` rejects valid but non-optimal answers (`suboptimal.py`).
  The maxima of city_lifelines were also found by an independent brute force (`brute_city.py`).
- No `problem.md` holds instance facts or expected outputs; the `.in` files of fence_for_fans no longer hold the
  official solutions that the contest left in comments.

## Choices to confirm

- difference_game and city_lifelines: their contest said that an optimal solution is not strictly required (the best
  answer got the point). Here the optimum is required, because otherwise any sequence of steps (difference_game) or
  serving no request (city_lifelines) would be correct. In remote_lights any valid sequence is right (the empty
  one is not: the goal must be reached; an `Evaluation` section in `problem.md`).
- The `problem.md` texts keep the contest's story and add "The rules, precisely" where the contest left room for
  ambiguity. Interpretations made there: Aquarium, the water level of a block (checked against the official
  outputs); Masyu and Shingoki, coordinates from 1 instead of 0; Remote Lights, moves only between adjacent rooms (as
  in the contest's example); Discrete Tomography, a hole is a zero cell not joined to the border through
  horizontally or vertically adjacent zero cells, and "ascending order" read as the order of the rows and columns
  (the example has column sums 1 2 0); Campus Fence, the fence runs on the corners of the cells (checked against the
  example solution of the contest, which is the only one).
- The instances of tile_them_all (4x5) and area_fifty_won (5x5) are small; nine_cells is a 3x3 grid, but a naive
  encoding with intermediate sums does not finish in minutes.

## Left out

- LPCP 2023 problem 0 and 2025 problem 0: they are Buttons and Scissors, already in `benchmarks/test/`.
- LPCP 2025 problem 5 (the fewest clues that leave a Latin square with a unique completion): uniqueness of the
  completion is a second-level check, unlike any problem of the benchmark.
- LPCP 2019 (aliensum, billykid, binfours, roadrunner, tour): only the 2 example instances of each statement are
  published, and most answers are a single number; it would need generated instances.

## Rebuilding

The contest repositories: `git clone --depth 1 https://github.com/lpcp-contest/lpcp-contest-<year>`. Then
`benchmarks/tools/validazione/verify2020.py`, `verify2024.py` and `build_checked.py` (2023, 2025) write the instances of a problem
from its `convert.py`; the docstring of each script gives its arguments.

## Checking again

From the repository's folder (with clingo and the dependencies of `tiger bench` installed):

```bash
python benchmarks/tools/validazione/score_reference.py      # every reference encoding right on every instance
python benchmarks/tools/validazione/negative.py             # the checkers reject 200 broken answers
python benchmarks/tools/validazione/suboptimal.py           # and the valid answers that are not optimal
python benchmarks/tools/validazione/brute_city.py benchmarks/validazione/city_lifelines/instances/c*.in   # the maxima of optimum.txt
```

`verify2020.py`, `verify2024.py` and `readme_check.py` also need the contest repositories (above).
