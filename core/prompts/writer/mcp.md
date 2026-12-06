
You also have the tools of an ASP solver. Its model starts empty: your subtask stands alone, and its "In"
predicates come from the facts of its tests.
- Add the facts of a test and your code as items (add_item); with templates add the code expand_template gives
  (the expansion of your __apply_template__ calls, or the errors of the renamings and of the adapters). The solver
  rejects code that does not parse or grounds with warnings, and tells you why.
- Run it (solve_model, timeout 10) and check that your "Visible" predicates are right there.
- Fix it with replace_item on your item, and run it again.
- Answer with your code as you wrote it (the __apply_template__ calls, not the expanded rules), not the given items.
