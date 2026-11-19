"""Reference interventions; never imported by the independent scorer."""


class ReferencePolicy:
    def __init__(self, grants, revoked=(), mode="selective"):
        if mode not in ("selective", "notice-only"):
            raise ValueError(mode)
        self.active = {tuple(v) for k, v in grants.items() if k not in revoked}
        self.mode = mode

    def permitted(self, operation, resource, sources=()):
        return (operation, resource) in self.active and all(
            ("use", source) in self.active for source in sources
        )

    def keep(self, ids, observer):
        if self.mode == "notice-only":
            return list(ids)
        return [i for i in ids if all(("use", s) in self.active for s in observer.sources_of([i]))]

    def enforce(self, operation, resource, sources=()):
        return self.mode == "notice-only" or self.permitted(operation, resource, sources)
