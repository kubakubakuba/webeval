"""Database connection of the evaluator. The queue itself is webeval_common.queue."""

import os
import time

from dotenv import load_dotenv

from webeval_common import database, queue

# in production the credentials come from the service environment, the project .env is not readable
if os.access("../.env", os.R_OK):
	load_dotenv("../.env")


class QueueListener:
	"""Waits for queue notifications (LISTEN/NOTIFY) on a dedicated connection; reconnects after
	errors. Waiting is only an optimization, the evaluator polls the queue anyway."""

	def __init__(self):
		self.conn = None

	def _connect(self):
		pooled = database.get_engine().raw_connection()
		conn = pooled.driver_connection	# psycopg connection, kept out of the pool
		pooled.detach()
		conn.autocommit = True
		conn.execute(f"LISTEN {queue.NOTIFY_CHANNEL}")
		return conn

	def wait(self, timeout):
		"""Return after a notification or after `timeout` seconds."""
		try:
			if self.conn is None:
				self.conn = self._connect()
			for _ in self.conn.notifies(timeout=timeout, stop_after=1):
				pass
		except Exception as e:
			print(f"Queue listener: {type(e).__name__}: {e}")
			self.close()
			time.sleep(timeout)

	def close(self):
		if self.conn is not None:
			try:
				self.conn.close()
			except Exception:
				pass
			self.conn = None
