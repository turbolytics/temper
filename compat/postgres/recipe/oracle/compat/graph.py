"""Objects whose state a non-matching write diverged, for one database.

A write that doesn't match PostgreSQL diverges what it wrote, with that
statement as the root. A write whose inputs are diverged diverges its targets
too, keeping the original root, even when its own output matches. A matching
DROP, CREATE or TRUNCATE replaces an object's state outright and clears it,
and a rollback restores the map saved when the transaction or savepoint
began. Reading a view reads its sources. What the parse tree can't show is
assumed not diverged (access.py), so the graph can miss a knock-on but never
invents one.
"""
from compat.access import Access

# Outcomes after which a statement's writes may have left different state.
DIVERGING = {"differs", "refused", "documented", "crash", "timeout"}


class Diverged:
    def __init__(self):
        self.map = {}     # name -> {"file", "line"} of the root statement
        self.views = {}   # view name -> the relations it reads
        self.frames = []  # [(savepoint name or None for the transaction, saved map)]

    def objects(self) -> dict:
        return dict(self.map)

    def _expand(self, names) -> set:
        out, todo = set(), list(names)
        while todo:
            n = todo.pop()
            if n in out:
                continue
            out.add(n)
            todo.extend(self.views.get(n, ()))
        return out

    def _diverged(self, names) -> dict:
        return {n: self.map[n] for n in sorted(self._expand(names)) if n in self.map}

    def touched(self, acc: Access) -> dict:
        """The diverged objects among what the statement reads or writes."""
        return self._diverged(acc.reads | acc.writes)

    def _txn(self, kind, name):
        if kind == "begin":
            self.frames = [(None, dict(self.map))]
        elif kind == "savepoint":
            self.frames.append((name, dict(self.map)))
        elif kind == "rollback":
            if self.frames:
                self.map = dict(self.frames[0][1])
            self.frames = []
        elif kind == "rollback_to":
            for i in range(len(self.frames) - 1, -1, -1):
                if self.frames[i][0] == name:
                    self.map = dict(self.frames[i][1])
                    del self.frames[i + 1:]  # the savepoint itself survives ROLLBACK TO
                    break
        elif kind == "release":
            for i in range(len(self.frames) - 1, -1, -1):
                if self.frames[i][0] == name:
                    del self.frames[i:]
                    break
        elif kind == "commit":
            self.frames = []

    def after(self, acc: Access, at: dict, outcome: str) -> None:
        inputs = self._diverged(acc.reads)  # before this statement changes anything
        self.views.update(acc.view_sources)
        if acc.txn:
            self._txn(*acc.txn)
        if outcome == "match":
            for n in acc.creates | acc.drops | acc.truncates:
                self.map.pop(n, None)
            for n in acc.drops:
                self.views.pop(n, None)
        targets = acc.writes | acc.creates
        if targets and (outcome in DIVERGING or inputs):
            root = next(iter(inputs.values())) if inputs else dict(at)
            for n in targets:
                self.map[n] = root
