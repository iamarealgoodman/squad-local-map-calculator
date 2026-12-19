"""Stable target numbering and versioned local plan persistence."""
from dataclasses import dataclass, field
import math


@dataclass
class TargetPlan:
    mortar: tuple | None = None
    targets: list = field(default_factory=list)
    active_id: int | None = None
    next_id: int = 1

    def add(self, position):
        identifier = self.next_id
        self.next_id += 1
        self.targets.append({'id': identifier, 'position': tuple(position)})
        self.active_id = identifier
        return identifier

    def active(self):
        return next((t for t in self.targets if t['id'] == self.active_id), None)

    def remove(self, identifier):
        self.targets = [t for t in self.targets if t['id'] != identifier]
        if self.active_id == identifier:
            self.active_id = self.targets[-1]['id'] if self.targets else None

    def clear(self):
        self.mortar = None
        self.targets.clear()
        self.active_id = None
        self.next_id = 1

    def export(self):
        return {'mortar': self.mortar, 'targets': self.targets,
                'active_id': self.active_id, 'next_id': self.next_id}

    def shift_x(self, delta, width):
        """Move saved locations with a corrected wrap-around reference bitmap."""
        if self.mortar is not None:
            self.mortar = ((self.mortar[0] + delta) % width, self.mortar[1])
        for target in self.targets:
            x, y = target['position']
            target['position'] = ((x + delta) % width, y)
        return self

    @classmethod
    def restore(cls, data):
        def point(p):
            if isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(x, (float, int)) and math.isfinite(x) and x >= 0 for x in p):
                return tuple(p)
            return None
        plan = cls(mortar=point(data.get('mortar')))
        ids = set()
        for t in data.get('targets', []):
            identifier, position = t.get('id'), point(t.get('position'))
            if isinstance(identifier, int) and identifier > 0 and identifier not in ids and position:
                plan.targets.append({'id': identifier, 'position': position})
                ids.add(identifier)
        plan.active_id = data.get('active_id') if data.get('active_id') in ids else (plan.targets[-1]['id'] if plan.targets else None)
        plan.next_id = max(max(ids, default=0)+1, int(data.get('next_id', 1)))
        return plan
