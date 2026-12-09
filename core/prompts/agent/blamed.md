The final encoding {final_path} applied this template with {call}, ran with wrong results, and the failure was put on
this subtask ({why}):
{report}
Its tests above pass, so the case it gets wrong is one they do not cover. Find that case from the run, on the
predicates of this subtask (its In and Visible, as the call renames them), and write it as a test: your answer
gives it with the code ("tests"). Then fix the code so that it passes all its tests.
