"""Meta efêmera de verificações individuais na janela de revisão."""


def _compatible_snapshot(data):
    return (isinstance(data, dict) and type(data.get("version")) is int
            and data["version"] == 1 and "goal" in data)


def _valid_verified_ids(ids, goal):
    if not isinstance(ids, list) or any(type(item) is not int or item <= 0 for item in ids):
        return False
    return len(set(ids)) == len(ids) and not (goal is None and ids)


class ReviewSession:
    def __init__(self):
        self.goal = None
        self._verified_ids = set()

    def set_goal(self, goal):
        if type(goal) is not int or not 1 <= goal <= 10000:
            raise ValueError("A meta deve ser um inteiro entre 1 e 10000.")
        self.goal = goal

    def record_verification(self, comment_id):
        if self.goal is not None and type(comment_id) is int and comment_id > 0:
            self._verified_ids.add(comment_id)

    @property
    def count(self):
        return len(self._verified_ids)

    @property
    def remaining(self):
        return max(0, self.goal - self.count) if self.goal is not None else None

    def reset(self):
        self.goal = None
        self._verified_ids.clear()

    def snapshot(self):
        return {"version": 1, "goal": self.goal, "verified_ids": sorted(self._verified_ids)}

    @classmethod
    def from_snapshot(cls, data):
        if not _compatible_snapshot(data):
            raise ValueError("Sessão de revisão incompatível.")
        goal = data.get("goal")
        ids = data.get("verified_ids")
        if not _valid_verified_ids(ids, goal):
            raise ValueError("Itens da sessão inválidos.")
        session = cls()
        if goal is not None:
            session.set_goal(goal)
        session._verified_ids = set(ids)
        return session

    def summary(self):
        if self.goal is None:
            return "Nenhuma meta de revisão definida nesta janela."
        return (f"Sessão: {self.count} de {self.goal} itens verificados individualmente. "
                f"Faltam {self.remaining}. Contagem por item distinto; inclui reverificações, "
                "mas não inclui lotes nem propagação. Guarde o ponto de revisão para retomar depois.")
