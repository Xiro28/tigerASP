#!/usr/bin/env python3

"""
Example input:

3 4
13
fill_a
a_to_b
fill_a
a_to_b
drop_b
a_to_b
fill_a
a_to_b
drop_b
a_to_b
fill_a
a_to_b
fill_a

"""

import sys
from pathlib import Path

# Changed from the contest's: the sequence must be a longest one (optimum.txt: "<A> <B> <longest>" per line), and the initial
# configuration counts among those not to repeat.
OPTIMUM = {(a, b): n for a, b, n in (map(int, line.split()) for line in (Path(__file__).parent / "optimum.txt").read_text().splitlines())}


def pretty_print(step, action, ca, cb, a, b):
    print(f'STEP {step:2} - {action:8}', end='')

    print('[', end='')
    print('■' * a, end='')
    print(' ' * (ca - a), end='')
    print(']', end=' ')

    print('[', end='')
    print('■' * b, end='')
    print(' ' * (cb - b), end='')
    print(']')


try:
    max_length = 70

    ca, cb = [int(x) for x in input().split()]
    length = int(input())

    do = []
    for _ in range(length):
        do.append(input().strip())

    if length > max_length:
        sys.exit(f"Longer than acceptable!")


    a, b = 0, 0
    seen = {(a,b)}
    pretty_print(0, 'start', ca, cb, a, b)
    for step in range(len(do)):
        action = do[step]
        if action == 'fill_a':
            a = ca
        elif action == 'fill_b':
            b = cb
        elif action == 'drop_a':
            a = 0
        elif action == 'drop_b':
            b = 0
        elif action == 'a_to_b':
            d = min(a, cb-b)
            a -= d
            b += d
        elif action == 'b_to_a':
            d = min(b, ca-a)
            a += d
            b -= d
        else:
            sys.exit(f"Unknown action: {action}")
        
        pretty_print(step+1, action, ca, cb, a, b)
        if (a,b) in seen:
            sys.exit(f"Repeated configutation!")
        seen.add((a,b))


    if (ca, cb) not in OPTIMUM:
        sys.exit("The longest sequence of this instance is not known (optimum.txt)")
    if length < OPTIMUM[ca, cb]:
        sys.exit(f"The sequence is valid but it has {length} actions: it is not the longest")

    print("CORRECT!")

except Exception as e:
    sys.exit(e)
    