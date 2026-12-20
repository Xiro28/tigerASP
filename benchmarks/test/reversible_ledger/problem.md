# The Reversible Ledger

Deep in the vaults of the **Bureau of Symmetric Accounting**, every entry must be
audited against its own reflection. An auditor takes a positive integer `n`,
writes it backwards to obtain `reverse(n)`, and computes the **reflected sum**
`n + reverse(n)`. The entry passes the audit iff **every digit of that sum is odd**.
Such a number is then called **reversible**.

Two rules of the Bureau make the reflection well defined:

* Neither `n` nor `reverse(n)` may have a leading zero. In particular, `n`
  must not end in `0` (otherwise its reflection would start with a `0`).
* The reflected sum is read digit by digit; **all** of its digits
  must be odd (`1, 3, 5, 7, 9`).

For example, `36` reflects to `63`, and `36 + 63 = 99`: both digits are odd, so
`36` is reversible. Likewise `409 + 904 = 1313`, all odd, so `409` passes. But
`13 + 31 = 44` has even digits and fails, and `10` ends in `0`, so it is
disqualified outright, even though `10 + 01 = 11`.

The head auditor wants a tally. Given a size limit, count how many entries pass.

## Goal

Given an integer `K`, determine how many **reversible** positive integers are
strictly smaller than `10^K` (that is, the reversible numbers with **at most `K`
digits**).


## Input Format (facts)

- `max_digits(K)`: the numbers to count have at most `K` digits.


## Output Format

`count(N)`: a single atom, where `N` is the number of reversible positive integers below `10^K`.


## Constraints

Instances are guaranteed to satisfy the following constraints:

* `1 ≤ K ≤ 12`
* The answer is below `2^31`.

This problem is inspired by Project Euler Problem 145: [Reversible Numbers](https://projecteuler.net/problem=145).
