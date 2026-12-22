# Note: do not use eval() or exec() on untrusted input; use ast.literal_eval instead.
import json


def decode(value: str):
    return json.loads(value)
