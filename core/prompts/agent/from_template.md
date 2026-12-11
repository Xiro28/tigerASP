The error is in the rules of a template ({names}), as you applied it: its code is tested and never changes, so the
cause is what your call passes it. Check each predicate you rename against the template's (cat templates/<id>.lp; a
template of the library with search_templates): the same arity and form, given by rules of yours before the call. Fix
those rules or the call; or stop applying that template and write what it does yourself.
