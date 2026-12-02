---
outline: deep
---

# Admin panel

![Admin panel](../img/admin.png)

## Access to admin panel

All user that have the `is admin` flag set in the database have access to this. The admin panel is located at `/admin`.

### User management

Select a user from the dropdown menu and click on the neighboring button to ban or unban the user.

![ban unban](../img/ban-unban.png)

Similar input fields are available for country and organization reset.

#### User groups

Users can be managed into groups and organizations by a `Set group for user` section. Users select a country and organization on their [profile page](../user/profile), they can then be assigned into study groups by an administrator.

::: info
Users are able to select their country and organization only from a select list defined in `/web/static/organizations.json`. If you need to add another organization to the list you can do so in the following format:
```json
{
		"web_pages": [
			"https://fel.cvut.cz/en"
		],
		"name": "FEE CTU in Prague",
		"alpha_two_code": "CZ",
		"state-province": null,
		"domains": [
			"cvut.cz",
			"fit.cvut.cz",
			"fel.cvut.cz"
		],
		"country": "Czech Republic"
}
```
The list of universities is managed by [university-domains-list](https://github.com/Hipo/university-domains-list).
:::

#### Reset user scores

You can reset all user scores in the `Reset user scores` section. This removes the user's best results from the scoreboards; their submissions and the last result of each task stay, and the next accepted submission becomes the new best result.

#### Hiding users from the scoreboards

`Filter` hides a user (e.g. a teacher's test account) from all scoreboards, `Unfilter` shows them again. Hidden users are marked `HIDDEN` in the user list.

![User groups](../img/usergroups.png)

### Task re-evaluation and submission inspection

Apart from access to the admin panel, administrators have also the ability to inspect all submissions by clicking the eye icon next to the score. They can also click on the arrow icon, to clear the score and set the task for re-evaluation.

::: details
The re-evaluate button sends a database query to queue up a new submission with the source code of the best submission of the user. This is done by a POST request to `/admin/reevaluate/<task_id>/<user_id>/<is_best>` (the user id is the account's UUID), e.g. `/admin/reevaluate/1/<user_id>/1`. You can force re-evaluation of the latest submission by changing the `is_best` parameter to `0`: `/admin/reevaluate/1/<user_id>/0`.
:::

### Changing the task order, creating and renaming the tasks

You can change the task order, by dragging the tasks in the table on the right side of the page. After you arrange the tasks in the desired order, click on the corresponding button to save the changes.

Task creation, renaming and path changes can be managed by the buttons below the task table.

::: warning
In the task creation dialogs, no task is actually created. You need to manually create a task `.toml` file in the tasks directory (`TASKS_DIR`). Then you enter the file name in the corresponding input field; only the file name is stored, task files are always read from `TASKS_DIR`.
:::

### Task and template editors

The task editor saves a task file only when it is valid: the TOML must parse and the parts the
evaluator relies on must be present and have the right types (see [Task creation](./tasks)). The
error is shown instead of saving, and the previous file stays in place. A task file that was broken
outside the editor makes the task unavailable (and is reported in the application log) instead of
failing pages.

The `Check & preview` button validates the editor content without saving it and shows the task
description as students will see it, the testcases (and which are private), the scoring testcase,
whether the template file exists and the submission window.

### Testing a solution

Below the task editor, `Test a solution` evaluates a solution with the **saved** task file, e.g. a
reference solution after the testcases changed. `Start from the task's template` loads the
starting code. The submission window and the global submission switch do not apply, so tasks can
be tested before they open; the result, score and a link to the log appear below the button. The
test counts as your own submission of the task.

### Evaluation queue

`/admin/queue` shows how many submissions wait and how long the oldest one has waited, what is
being evaluated (by which evaluator process, until when its claim is valid), the evaluator
processes with the time they were last seen, and the internal evaluator errors of the last week.

- **Retry the failed submissions** evaluates again every submission that ended with an internal
  evaluator error and is still its user's last one.
- **Re-evaluate a task**, after changing its testcases: every user's best submission (or the last
  one, for users without an accepted solution) is evaluated again, and its result replaces the best
  one. Users whose newest upload still waits are skipped, it is evaluated with the new task file.
  The re-evaluations count towards `MAX_PENDING_TOTAL` (default 500 waiting submissions): while
  more submissions than that wait, students get "The evaluator is busy". Re-evaluate large tasks
  outside of busy times, or raise the limit.
- **Export results** downloads a CSV of the best result of every user per task (score, scoreboard
  points, upload time, number of submissions), optionally for one task, study group or
  organization. Points are ranked among the exported users. Users hidden from the scoreboards are
  left out unless selected.

Administrators can open every user's submission history from the task page (clock icon in the table
of all submissions).

### Confirming your identity

The task and template editors and the API key page change what the evaluator runs or what other
programs may do, so they ask for your password again (or a new CTU SSO login) when you logged in
more than 30 minutes ago. The confirmation is valid for 30 minutes after the last use.

### Admin API keys

`/admin/apikeys` creates keys for the admin API (`POST /api/submit`, which submits for any user;
the usual submission checks apply). The key is shown once, only its SHA-256 digest is stored. A key
works only while it is active and its creator is an administrator: removing someone's
administrator rights (or banning them) disables their keys too.

### Audit log

Every action in the admin panel and every change made through the admin API is recorded in the
audit log (`/admin/audit`): who, when, from which address, the action and its target, and the result.

