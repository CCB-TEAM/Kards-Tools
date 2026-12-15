"""Check the current library's input roles and return relays before any tests."""
from .. import bytecode, field_evidence, helper_evidence
from ..bytecode import require
from . import project


def inspect(body):
    f = bytecode.decode(body)
    table = field_evidence.function_map(body, f)
    shapes = {41: "object num num byte bool bool bool", 51: "object num num bool bool bool out:bool",
              60: "byte num out:num", 64: "num byte num bool bool out:list num",
              143: "out:object out:num byte", 157: "out:num"}
    require(set(shapes) == set(project.ALLOWED_SHARED.values()), "incomplete_shared_contract")
    matching = {}
    for i, shape in shapes.items():
        matches = [n for n, fn in f.items() if helper_evidence._signature(fn) == shape]
        require(matches == ([148, 157] if i == 157 else [i]), "declaration_changed")
        matching[str(i)] = matches
    turn, discard, location = f[157], f[60], f[143]
    for fn, output_at in ((turn, [45]), (location, [63, 82])):
        first = fn.steps[0]
        require(first[0] == "on" and first[1][0] == "member" and first[2][:2] == ("call", 69)
                and table[first[2][2], 0] == fn.index, "relay_changed")
        args = first[2][3]
        require(args[:len(fn.inputs)] == [("var", k) for k in fn.inputs], "relay_inputs")
        for pin, pc, arg in zip(fn.outputs, output_at, args[len(fn.inputs):], strict=True):
            require(fn.steps[pc] == ("set", ("var", pin), arg), "relay_outputs")
    require(turn.steps[0][1] == location.steps[0][1] and f[97].inputs == turn.outputs
            and f[148].steps[0][2][2][0] == "member", "turn_source")
    require(discard.inputs[0] == location.inputs[0] == f[64].inputs[1], "shared_side")
    for pc, expected in ((5, 111), (610, 151), (713, 58)):
        call = discard.steps[pc]
        require(call[:2] == ("call", 69) and table[call[2], 0] == expected, "discard_dependency")
    selected = discard.steps[610][3][2]
    argument = discard.steps[713][3][0]
    require(argument[:2] == ("on", selected) and argument[2] == ("member", f[118].inputs[0][0])
            and discard.steps[713][3][1] == ("var", discard.inputs[1])
            and discard.steps[778] == ("set", ("var", discard.outputs[0]), argument), "discard_result")
    require(f[51].steps[0][2][3][0] == ("var", f[51].inputs[0])
            and f[41].steps[28][2][3][0] == ("var", f[41].inputs[0]), "target_slot")
    return dict(declarations=project.ALLOWED_SHARED, matching_signatures=matching,
                turn_relay_pc=45, location_relay_pc=[63, 82], discard_result_pc=778,
                discard_dependencies=[111, 151, 58], damage_result_confirmed=False)
