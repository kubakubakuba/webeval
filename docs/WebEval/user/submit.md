---
outline: deep
---

# Solving a task

## UI Overview

On the front page, you can see a list of tasks available for submission. They are ordered by a level of difficulty, so we recommend starting with the first ones and subsequently moving to more difficult tasks.

Let us use the first task as an example of the user interface.

### Task description

On the left of the page, you can see the task description. Here you can see the task name, description, and the input and output format.

![Left](../img/uileft.png)

### Results

In the middle of the page, there is a section for the results of your submissions. The score is determined by the runtime of the program in cycles.

![Middle](../img/uimid.png)

### Leaderboard

Here you can see the run times of other users that have submitted the task. You can see your best solution in green and your last in yellow.

Your username is displayed in the brackets, your display name is displayed in displayed in front of it. If you click on the eye icon, you can see your submission source code.

![Right](../img/uiright.png)

## Writing a solution to the task

The first task asks us to write a program, that loads a value `10` into register `a1`, and load a value `12` into `a2`. It then should add the values and store the result in `a3`.

One of the possible solutions to this task can for example be:

```asm
.globl _start

_start:

	li a1,10
	li a2,12
	add a3, a1, a2

	ebreak
```

## Submitting a solution

Click on the `Submit` a solution button, this page will open:

Write your solution in the integrated editor, and submit it. You can view the starting template for the task by clicking on the `Reset` button.

![submit](../img/submit.png)

You will see that the solution is being evaluated:

![pending](../img/pending.png)

While it waits, the status tells you how many submissions are ahead of yours in the queue, and when
it is being evaluated. After a while you can see the page reload and the leaderboard update:

![leaderboard2](../img/leaderboard2.png)

If you do not see an `Accepted` status, check some other possible errors [here](./results).

When the assembler or the compiler reports errors, the editor marks the lines (hover over the red
dot for the message) and lists them above the editor; click a line number to jump to it.

### Unsent code is kept

The editor keeps your code in the browser while it differs from your last upload. If you close the
tab, your session expires or an upload is refused, the next time you open the task's editor it
offers to restore the code.

## Your submissions

`All your submissions` on the task page lists every upload with its time, result and score; your
best one is green. For each you can view the source and the evaluation log, download it, or open it
in the editor to continue from that version. Pick two submissions in the `Old` and `New` columns and
click `Compare selected` to see what changed between them.

Sources of old submissions (by default older than a year) that are neither your last nor your best
one are removed; their results stay in the list.