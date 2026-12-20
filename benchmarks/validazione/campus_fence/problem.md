# Professors vs. Students: The Campus Conundrum

You are designing a winding fence around the secretive **Professors' Lounge**.
The fence must keep **professors** safely enclosed **inside**, while **students** eager for office hours are left **outside**.

The finished fence must form **one continuous loop**, a closed circuit that does **not touch or cross itself**.

- A **black circle** represents a spot where the fence must make a **90° turn**, and it must be flanked by straight segments on both sides. This is a formal, rule-bound transition.
- A **white circle** represents a more relaxed rule: the fence must continue **straight through**, but must also make at least one **turn** immediately before or after the circle.
- Cells marked with **dotted circles** are **outposts** located **inside** the fence. Each outpost must be able to **see** a number of cells equal to the digit shown (counting **up, down, left, and right**, including the outpost itself) before a fence segment blocks the view in each direction. In other words, the number tells how many cells are visible **from the outpost** (not counting diagonals), until hitting a fence in each direction.
- Cells with **uncircled digits** represent **administrative staff** enforcing **vague procedural rules** that nobody fully understands (not even themselves). Each administrator insists on being surrounded by **exactly as many fence segments** as the number on their desk... for reasons buried deep in a filing cabinet no one's allowed to open. They might be **inside or outside** the fence (that part was left ambiguous in the memo). The only thing everyone agrees on: **get the number of fence segments right**, or face paperwork.

The rules, precisely:

- The campus is a grid of cells; its points are the corners of the cells. Point `(R,C)` is the corner shared by cells `(R-1,C-1)`, `(R-1,C)`, `(R,C-1)` and `(R,C)`, so the points have rows `1..Nr+1` and columns `1..Nc+1`, and cell `(R,C)` has corners `(R,C)`, `(R,C+1)`, `(R+1,C)` and `(R+1,C+1)`.
- A fence segment joins two horizontally or vertically adjacent points, along a side of a cell. Every point is the endpoint of either no segment or exactly two, and the segments form one single closed loop.
- A cell is inside the fence when it is enclosed by the loop, outside otherwise. Professors and outposts are in cells inside the fence, students in cells outside.
- Black and white circles are on points, and the loop passes through them. At a black circle the loop turns (one horizontal and one vertical segment), and from the black circle it goes straight on for at least two segments in both directions: the point adjacent to it along the loop continues in the same direction. At a white circle the loop goes straight (two horizontal or two vertical segments), and at least one of the two points adjacent to it along the loop is a turn.
- An outpost sees its own cell and, in each of the four directions, the consecutive cells up to the first side that is a fence segment (or up to the border of the campus).
- An administrator's number is the number of sides of its cell (among the four) that are fence segments.


## Input Format (facts)

- `campus(Nr,Nc)`: the campus has `Nr` rows of cells (`1..Nr`, from top to bottom) and `Nc` columns of cells (`1..Nc`, from left to right).
- `professor(R,C)`: a professor is in cell `(R,C)`.
- `student(R,C)`: a student is in cell `(R,C)`.
- `black(R,C)`: a black circle is on point `(R,C)`.
- `white(R,C)`: a white circle is on point `(R,C)`.
- `outpost(R,C,V)`: an outpost in cell `(R,C)` sees exactly `V` cells.
- `admin(R,C,V)`: an administrator in cell `(R,C)` is surrounded by exactly `V` fence segments.


## Output Format

`fence(R,C,R2,C2)`: a fence segment joins point `(R,C)` and point `(R2,C2)`, where either `R2 = R` and `C2 = C+1`, or `R2 = R+1` and `C2 = C`. One atom for every segment of the fence.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `Nr` does not exceed 15
- `Nc` does not exceed 27
