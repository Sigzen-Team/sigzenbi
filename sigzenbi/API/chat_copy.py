"""The readable copy of a user's own chats, kept on THIS site (owner decision 2026-12-11).

The SigzenBI server stores a chat with names and figures hidden ("[name]", "[figure]", no rows),
so nothing of the customer's lives there. While a turn is fresh it still answers in full; this
module keeps that full answer, and the question as typed, in the customer's own database, and puts
them back when the same user reopens the chat. The SigzenBI server never sees this copy.

Everything here is best effort: a copy that cannot be saved or read leaves the chat exactly as the
SigzenBI server sent it, never an error in front of the user.
"""
import copy
import json
import re

import frappe

DOCTYPE = "SigzenBI Chat Copy"
# What the SigzenBI server writes in place of a hidden name or figure (its stored-chat wire format).
HIDDEN = re.compile(r"\[(?:name|figure)\]")
# The fields that carry an answer's figures, dropped by the server once the answer is old.
FIGURE_FIELDS = ("rows", "columns", "columns_typed", "money_scale")


def _restore(central, mine):
	"""Central's value, with what it hid filled in from `mine`. Central decides everything else:
	a key it removed (an old plan's buttons) stays removed, a value it changed stays changed."""
	if isinstance(central, str):
		return mine if isinstance(mine, str) and HIDDEN.search(central) else central
	if isinstance(central, dict) and isinstance(mine, dict):
		out = {k: _restore(v, mine[k]) if k in mine else v for k, v in central.items()}
		if central.get("rows_dropped") and mine.get("rows"):
			out.update({k: mine[k] for k in FIGURE_FIELDS if k in mine})
			out["rows_dropped"] = False
		return out
	if isinstance(central, list) and isinstance(mine, list) and len(central) == len(mine):
		return [_restore(c, m) for c, m in zip(central, mine)]
	return central


def restore_events(events, copies):
	"""Central's chat events with each turn's hidden words and figures put back from `copies`
	({turn_id: {"question": str, "events": [answer events]}}). An answer event is matched to the
	copy's by its place in the turn and its type; anything that does not line up is left alone."""
	place = {}
	out = []
	for ev in events:
		mine = copies.get(ev.get("turn_id")) if isinstance(ev, dict) else None
		if not mine:
			out.append(ev)
			continue
		if ev.get("type") == "user":
			out.append(_restore(ev, {"text": mine.get("question")}) if mine.get("question") else ev)
			continue
		if ev.get("type") == "cost":
			out.append(ev)
			continue
		i = place[ev["turn_id"]] = place.get(ev["turn_id"], -1) + 1
		answer = (mine.get("events") or [])
		twin = answer[i] if i < len(answer) else None
		out.append(_restore(ev, twin) if isinstance(twin, dict) and twin.get("type") == ev.get("type") else ev)
	return out


def restore_title(title, first_question):
	"""A chat title the server hid is the user's first question, as they typed it."""
	if title and first_question and HIDDEN.search(title):
		return first_question.strip()[:140]
	return title


def _copies(chat_user, chat_ids):
	rows = frappe.get_all(DOCTYPE, filters={"chat_user": chat_user, "chat_id": ("in", list(chat_ids))},
	                      fields=["chat_id", "turn_id", "question", "events"], order_by="creation asc",
	                      ignore_permissions=True)
	return rows


def _safe(fn):
	def wrapper(*args, **kwargs):
		try:
			return fn(*args, **kwargs)
		except Exception:
			frappe.log_error(title="SigzenBI chat copy", message=frappe.get_traceback())
			return args[-1] if fn.__name__.startswith("restore") else None
	wrapper.__name__ = fn.__name__
	return wrapper


def _upsert(chat_user, chat_id, turn_id, **values):
	if not (chat_user and chat_id and turn_id):
		return
	name = frappe.db.get_value(DOCTYPE, {"turn_id": turn_id}, ["name", "chat_user"], as_dict=True)
	if name and name.chat_user != chat_user:
		return                                   # never overwrite another user's copy
	if name:
		frappe.db.set_value(DOCTYPE, name.name, values, update_modified=False)
	else:
		frappe.get_doc(dict(doctype=DOCTYPE, chat_user=chat_user, chat_id=chat_id, turn_id=turn_id, **values)
		               ).insert(ignore_permissions=True)
	frappe.db.commit()


@_safe
def save_question(chat_user, chat_id, turn_id, question):
	_upsert(chat_user, chat_id, turn_id, question=str(question or ""))


@_safe
def save_answer(chat_user, chat_id, turn_id, events):
	_upsert(chat_user, chat_id, turn_id, events=json.dumps(events, default=str))


@_safe
def forget_chat(chat_user, chat_id):
	frappe.db.delete(DOCTYPE, {"chat_user": chat_user, "chat_id": chat_id})
	frappe.db.commit()


@_safe
def restore_chat(chat_user, resp):
	"""get_chat's response with the user's own words and figures back."""
	if not isinstance(resp, dict) or not resp.get("chat_id"):
		return resp
	rows = _copies(chat_user, [resp["chat_id"]])
	if not rows:
		return resp
	copies = {r.turn_id: {"question": r.question, "events": json.loads(r.events or "[]")} for r in rows}
	out = copy.deepcopy(resp)
	out["events"] = restore_events(out.get("events") or [], copies)
	out["title"] = restore_title(out.get("title"), next((r.question for r in rows if r.question), None))
	return out


@_safe
def restore_list(chat_user, resp):
	"""list_chats' response with hidden titles back from each chat's first question."""
	chats = (resp or {}).get("chats") if isinstance(resp, dict) else None
	hidden = [c.get("chat_id") for c in chats or [] if HIDDEN.search(c.get("title") or "")]
	if not hidden:
		return resp
	first = {}
	for r in _copies(chat_user, hidden):
		if r.question:
			first.setdefault(r.chat_id, r.question)
	out = copy.deepcopy(resp)
	for c in out["chats"]:
		c["title"] = restore_title(c.get("title"), first.get(c.get("chat_id")))
	return out
