"""Data access of the web application (SQLAlchemy models from webeval_common.models).

One module per domain; every function runs in its own short transaction and returns model
objects (detached, all columns loaded) or plain values, never raw rows to index into.
"""
