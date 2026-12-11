"""Key list per document type: the fields and tables Layer 2 looks for (backend/keys.json).
Edited on the inspector's Keys page. Names are matched exactly after `key_norm` (label.py)."""
import json
import os

TYPES = ("PO", "SI", "PSS")  # a PI (proforma invoice) is the PO type
PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "keys.json")


def _name(x, where):
    if not isinstance(x, dict) or not isinstance(x.get("key"), str) or not x["key"].strip():
        raise ValueError(f"{where}: needs a non-empty key")
    al = x.get("aliases", [])
    if not isinstance(al, list) or not all(isinstance(a, str) for a in al):
        raise ValueError(f"{where}: aliases must be a list of text")
    return {"key": x["key"].strip(), "aliases": [a.strip() for a in al if a.strip()]}


def _unique(items, where):
    seen = set()
    for x in items:
        if x["key"].casefold() in seen:
            raise ValueError(f"{where}: '{x['key']}' is listed twice")
        seen.add(x["key"].casefold())
    return items


def check(obj):
    """A validated, cleaned copy of a key list, or ValueError."""
    if not isinstance(obj, dict) or set(obj) - set(TYPES):
        raise ValueError(f"expected an object with the keys {list(TYPES)}")
    out = {}
    for t in TYPES:
        d = obj.get(t) or {}
        if not isinstance(d, dict) or not isinstance(d.get("fields", []), list) or not isinstance(d.get("tables", []), list):
            raise ValueError(f"{t}: expected {{fields: [], tables: []}}")
        fields = _unique([_name(f, f"{t} field {i + 1}") for i, f in enumerate(d.get("fields", []))], f"{t} fields")
        tables = []
        for i, tb in enumerate(d.get("tables", [])):
            key = _name({"key": tb.get("key") if isinstance(tb, dict) else None}, f"{t} table {i + 1}")["key"]
            cols = tb.get("columns", [])
            if not isinstance(cols, list) or not cols:
                raise ValueError(f"{t} table '{key}': add at least one column")
            tables.append({"key": key, "columns": _unique([_name(c, f"{t} table '{key}' column {j + 1}")
                                                           for j, c in enumerate(cols)], f"{t} table '{key}'")})
        out[t] = {"fields": fields, "tables": _unique(tables, f"{t} tables")}
    return out


def load(path=PATH):
    if not os.path.exists(path):
        return check({})
    with open(path, encoding="utf-8") as f:
        return check(json.load(f))


def save(obj, path=PATH):
    obj = check(obj)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return obj
