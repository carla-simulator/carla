"""The list of errors, warnings and notes a layout collects while it is built."""
from __future__ import annotations

from typing import Dict, List


class Diagnostics:
    def __init__(self):
        self.items: List[Dict[str, str]] = []

    def _add(self, sev, where, code, msg):
        self.items.append({"severity": sev, "where": where, "code": code, "message": msg})

    def error(self, where, code, msg):
        self._add("error", where, code, msg)

    def warn(self, where, code, msg):
        self._add("warning", where, code, msg)

    def info(self, where, code, msg):
        self._add("info", where, code, msg)

    def of(self, sev):
        return [d for d in self.items if d["severity"] == sev]
