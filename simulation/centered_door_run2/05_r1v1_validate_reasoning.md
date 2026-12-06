Validate (reasoning, with its tools; the answer is the line OK):
- clingo ran the program on every example without errors; the expected output matched.
- Coverage: S1 gives the central exit chips (the problem's definition, ceil(N/2)); S2 the cable, the largest sum of
  lengths removable keeping the entrance connected; S3 opens/1, the central chip within the cable or -1.
- The entrance condition "every central chip stays central" is not encoded: it holds whenever the network stays
  connected (removing wires only splits the pieces left by removing a chip, N unchanged), so the scope is the same.
- Wirings: exit_chips/exit_wire/exit_central, entrance_chips/entrance_wire/cable, exit_central/distance/cable/opens:
  same forms and meanings.
- run_program on two cases made up (validate/r1_case1.lp, r1_case2.lp): cable 14 = 4 + 10 on a square with a
  diagonal, central exit chips 1 2 3 on a path of 5, opens(2) when its distance is 14, opens(-1) when it is 15.
