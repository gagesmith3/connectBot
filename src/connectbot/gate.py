"""
The money gate. Runs on every response before Claude, its scripts, the logs or a
[DEV] trace can see it.

Three levels:
  hidden from everyone   costs, margins, markups, internal rates, labor/overhead:
                         the entry's `hidden` paths, plus any key whose name matches
                         HIDDEN_NAME (catches a cost field Core adds tomorrow)
  sales list, DM only    sales dollars and sell prices: the entry's `restricted`
                         paths, and whole entries with audience = "sales"
  open                   everything else

Paths use dotted keys with "[]" for "every element of this list"
(`data[].lines[].rates`); a path naming an object removes the whole subtree.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from .catalog import Entry, load_defaults

HIDDEN_NAME = re.compile(load_defaults().hidden_name_pattern)


@dataclass(frozen=True)
class Audience:
    user_id: str
    is_dm: bool
    sales: bool


def for_user(user_id: str, is_dm: bool, sales_access_users: set[str]) -> Audience:
    """Sales dollars only for a named user on the list, and only in a DM.
    An empty list means nobody."""
    allowed = bool(user_id) and user_id in sales_access_users and is_dm
    return Audience(user_id=user_id, is_dm=is_dm, sales=allowed)


def apply_gate(entry: Entry, body: Any, audience: Audience) -> Any:
    if entry.audience == "sales" and not audience.sales:
        return {"error": "restricted"}
    gated = copy.deepcopy(body)
    for path in entry.hidden:
        _remove(gated, _tokens(path))
    _remove_hidden_names(gated, "", set(entry.open))
    if not audience.sales:
        for path in entry.restricted:
            _remove(gated, _tokens(path))
    return gated


def _tokens(path: str) -> list[str]:
    return path.split(".")


def _remove(node: Any, tokens: list[str]) -> None:
    if not tokens:
        return
    head, rest = tokens[0], tokens[1:]
    is_list = head.endswith("[]")
    key = head[:-2] if is_list else head
    if not isinstance(node, dict) or key not in node:
        return
    if not rest and not is_list:
        del node[key]
        return
    child = node[key]
    if is_list:
        if not isinstance(child, list):
            return
        if not rest:
            del node[key]
            return
        for item in child:
            _remove(item, rest)
    else:
        _remove(child, rest)


def _remove_hidden_names(node: Any, prefix: str, keep: set[str]) -> None:
    if isinstance(node, dict):
        for key in list(node):
            path = f"{prefix}.{key}" if prefix else str(key)
            if HIDDEN_NAME.search(str(key)) and path not in keep:
                del node[key]
                continue
            _remove_hidden_names(node[key], path, keep)
    elif isinstance(node, list):
        for item in node:
            _remove_hidden_names(item, f"{prefix}[]", keep)
