import hashlib


def deterministic_uniform(random_seed: int, building_id: object, variable: str) -> float:
    """Stable draw in [0, 1) keyed by (random_seed, building_id, variable)."""
    key = f"{random_seed}|{building_id}|{variable}".encode()
    digest = hashlib.sha256(key).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def weighted_pick(categories: list, probabilities: list[float], draw: float) -> object:
    """Pick one category according to normalized probabilities and a [0, 1) draw."""
    total = sum(probabilities)
    cumulative = 0.0
    for category, probability in zip(categories, probabilities):
        cumulative += probability / total
        if draw < cumulative:
            return category
    return categories[-1]
