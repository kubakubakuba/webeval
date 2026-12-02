from flask import Blueprint, render_template, session

import task_files
from auth import check_admin
from store import submissions, tasks, users
from util import score_results, user_total_score

scoreboard_bp = Blueprint('scoreboard', __name__)


def _results(visible):
	"""task name -> best scores; frozen scoreboards (task.scoreboard_freeze) show the results uploaded
	before the freeze, except to administrators. Returns (results, {task name: freeze time})."""
	is_admin = check_admin()
	results, frozen = {}, {}
	for task in tasks.all_tasks():
		frozen_at = None if is_admin else task_files.scoreboard_frozen_at(task_files.load(task.path))
		results[task.name] = submissions.best_scores(task.id, visible, before=frozen_at)
		if frozen_at:
			frozen[task.name] = frozen_at.astimezone()
	return results, frozen


def _render(results, user=None, grouporg=None):
	"""results: (task name -> [(username, score, userid)] ordered by score, frozen task names)."""
	results, frozen = results
	results = score_results(results)

	user_ids = {}
	for task in results:
		for result in results[task]:
			user_ids[result[0]] = result[2]

	return render_template('scoreboard.html', sessions=session, submissions=results,
		total_score=user_total_score(results), user_ids=user_ids, user=user, grouporg=grouporg,
		displaynames=users.display_names(), frozen=frozen)


@scoreboard_bp.route('/scoreboard/')
def scoreboard():
	"""Display public scoreboard."""
	results = _results(submissions.public_only())
	user = users.get(session.get('user_id')) if 'user_id' in session else None
	return _render(results, user=user)


@scoreboard_bp.route('/scoreboard/grouporg/<int:type>/<string:grouporg>/')
def scoreboard_group(type, grouporg):
	"""Display scoreboard filtered by group or organization."""
	is_admin = check_admin()
	user = users.get(session.get('user_id')) if 'user_id' in session else None

	if type == 0:  # group
		if (user is None or user.group != grouporg) and not is_admin:
			return render_template('403.html'), 403
		visible = submissions.in_group(grouporg)
		group_text = "study group " + grouporg
	elif type == 1:  # organization
		if (user is None or user.organization != grouporg) and not is_admin:
			return render_template('403.html'), 403
		visible = submissions.in_organization(grouporg)
		group_text = grouporg
	else:
		return render_template('400.html'), 400

	results = _results(visible)
	return _render(results, grouporg=group_text)
