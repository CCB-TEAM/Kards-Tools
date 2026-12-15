"""Build paired native actions from entry names, costs and current option counts."""
from .. import compiler
from ..bytecode import require
from ..selection_scenes.probe import fixed_pool

PLAY, MOVE = "OnPlayedFromHand", "OnMoveToFrontline"


def choices(pg):
    if "GetChooseSpawnCards" in pg["locals"]:
        pool = fixed_pool(pg)
        require(pool and set(pool) == set(compiler.literal_cards(pg)), "selector_order")
        return list(pool)
    return []


def layouts(event, price, board):
    yield "empty", {}
    yield "offset", dict(slots=1, opposing=1, hq_index=1, hand=2)
    yield "occupied", dict(slots=2, opposing=2, hq_index=0, hand=2)
    yield "exact", dict(balance=price, hand=1)
    if price:
        yield "denied", dict(balance=price-1)
    if event == MOVE:
        yield "front_blocked", dict(front=5)
        yield "front_edge", dict(front=4)
        yield "hand_edge", dict(hand=9)
    else:
        yield "own_full", dict(slots=4)
        if board:
            yield "other_full", dict(opposing=4)
        yield "hand_edge", dict(hand=8)


def cases(key, program):
    definition = program["definition"]
    for event in sorted(program["entrypoints"]):
        require(event in (PLAY, MOVE), "untested_event")
        price = definition["operationcost" if event == MOVE else "kredits"]
        require(type(price) is int and 0 <= price <= 12, "unsupported_price")
        board = any(s.get("fn") == "SpawnCardOnBattlefield" for s in program["steps"])
        for choice in range(max(1, definition["chooseOneOptionCount"])):
            for pick in range(max(1, len(choices(program)))):
                for shape, changes in layouts(event, price, board):
                    for owner in (1, 2):
                        for enabled in (True, False):
                            scene = dict(name=key, event=event, owner=owner, mode=shape, choice=choice, pick=pick,
                                         slots=0, opposing=0, hq_index=0, balance=12, hand=0, front=0, enabled=enabled)
                            yield dict(scene, **changes)
