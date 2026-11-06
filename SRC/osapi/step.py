# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The ISO 10303-21 (STEP) reader the Big Picture's IFC is validated with — stdlib only.

A COPY, ON PURPOSE, of the reading half of DATABASE.server.BIM's `bim/ifc_read.py`
(itself the Python twin of contracts/src/ifc/step.ts): the values, `parse_step`, and
the query helpers `entities_by_type`, `inverse_index`, `deref`, `referrers`,
`unwrap`, `get_psets`, `ports`, `connections`. Copied rather than imported because
ifc_read.py imports the whole BIM package (the part model, the vocabulary data)
and this image carries none of it; `step_test.py` holds the two copies to the same
answers whenever the BIM checkout is beside this one, so a fix there that is not
made here fails a test rather than drifting (big-picture@2, IFC-CORE-DELTAS cad-6).

    'text' -> str     12 -> int     1.5 -> Real     .SINK. -> Enum('SINK')
    #12 -> Ref(12)    $ -> None     * -> DERIVED    (a,b) -> list
    IFCLABEL('x') -> Typed('IFCLABEL', 'x')         "0FF" -> Binary('0FF')
"""
import re
from dataclasses import dataclass, field

class StepError(ValueError):
    """A malformed STEP file (contracts/problems/problems.json code bad_input)."""
    code = "bad_input"


# ---------------------------------------------------------------- values

@dataclass(frozen=True)
class Real:
    value: float
    raw: str = None


@dataclass(frozen=True)
class Enum:
    value: str


@dataclass(frozen=True)
class Ref:
    id: int


@dataclass(frozen=True)
class Typed:
    type: str
    value: object


@dataclass(frozen=True)
class Binary:
    value: str


class _Derived:
    __slots__ = ()

    def __repr__(self):
        return "DERIVED"


DERIVED = _Derived()


@dataclass
class Record:
    type: str
    args: list


@dataclass
class Entity:
    id: int
    type: str
    args: list
    complex: list = None   # a complex instance #1=(A()B()); has type '' and its parts here


@dataclass
class StepFile:
    header: list
    entities: list
    by_id: dict
    _inverse: dict = field(default=None, repr=False)


# ---------------------------------------------------------------- reading

_WS = re.compile(r"(?:\s+|/\*.*?\*/)*", re.S)
_KEYWORD = re.compile(r"!?[A-Za-z_][A-Za-z0-9_-]*")
_REF = re.compile(r"#(\d+)")
_ENUM = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)\.")
_NUM = re.compile(r"[-+]?\d+(\.\d*)?([eE][-+]?\d+)?")
_PLAIN = re.compile(r"[^'\\]+")


class _Reader:
    def __init__(self, s):
        self.s = s
        self.i = 0

    def fail(self, msg):
        line = self.s.count("\n", 0, self.i) + 1
        raise StepError("STEP: %s at line %d" % (msg, line))

    def ws(self):
        m = _WS.match(self.s, self.i)
        self.i = m.end()
        if self.s.startswith("/*", self.i):
            self.fail("unterminated comment")

    def peek(self):
        self.ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def eat(self, ch):
        if self.peek() != ch:
            self.fail("expected '%s'" % ch)
        self.i += 1

    def keyword(self):
        self.ws()
        m = _KEYWORD.match(self.s, self.i)
        if not m:
            self.fail("expected a keyword")
        self.i = m.end()
        return m.group().upper()

    def record(self):
        t = self.keyword()
        return Record(t, self.list())

    def list(self):
        self.eat("(")
        out = []
        if self.peek() == ")":
            self.i += 1
            return out
        while True:
            out.append(self.value())
            c = self.peek()
            self.i += 1
            if c == ")":
                return out
            if c != ",":
                self.i -= 1
                self.fail("expected ',' or ')'")

    def value(self):
        c = self.peek()
        if c == "'":
            return self.string()
        if c == "(":
            return self.list()
        if c == "$":
            self.i += 1
            return None
        if c == "*":
            self.i += 1
            return DERIVED
        if c == "#":
            m = _REF.match(self.s, self.i)
            if not m:
                self.fail("bad reference")
            self.i = m.end()
            return Ref(int(m.group(1)))
        if c == ".":
            m = _ENUM.match(self.s, self.i)
            if not m:
                self.fail("bad enumeration")
            self.i = m.end()
            return Enum(m.group(1).upper())
        if c == '"':
            end = self.s.find('"', self.i + 1)
            if end < 0:
                self.fail("unterminated binary")
            v = self.s[self.i + 1:end]
            self.i = end + 1
            return Binary(v)
        if c and c in "-+0123456789":
            m = _NUM.match(self.s, self.i)
            if not m:
                self.fail("bad number")
            self.i = m.end()
            if m.group(1) is None and m.group(2) is None:
                return int(m.group())
            return Real(float(m.group()), m.group())
        if c and (c.isalpha() or c in "_!"):
            t = self.keyword()
            args = self.list()
            return Typed(t, args[0] if len(args) == 1 else args)
        self.fail("unexpected %r" % c if c else "unexpected end of file")

    def string(self):
        s = self.s
        i = self.i + 1
        out = []
        n = len(s)
        while True:
            if i >= n:
                self.fail("unterminated string")
            m = _PLAIN.match(s, i)
            if m:
                out.append(m.group())
                i = m.end()
                continue
            c = s[i]
            if c == "'":
                if s.startswith("'", i + 1):
                    out.append("'")
                    i += 2
                    continue
                self.i = i + 1
                return "".join(out)
            rest = s[i:i + 4]   # c is a backslash
            if rest.startswith("\\\\"):
                out.append("\\")
                i += 2
            elif rest in ("\\X2\\", "\\X4\\"):
                width = 4 if rest == "\\X2\\" else 8
                end = s.find("\\X0\\", i + 4)
                if end < 0:
                    self.i = i
                    self.fail("unterminated \\X2\\ or \\X4\\")
                hexs = s[i + 4:end]
                if len(hexs) % width or re.search(r"[^0-9A-Fa-f]", hexs):
                    self.i = i
                    self.fail("bad \\X2\\ or \\X4\\ hex")
                for k in range(0, len(hexs), width):
                    out.append(chr(int(hexs[k:k + width], 16)))
                i = end + 4
            elif rest.startswith("\\X\\"):
                try:
                    out.append(chr(int(s[i + 3:i + 5], 16)))
                except ValueError:
                    self.i = i
                    self.fail("bad \\X\\ hex")
                i += 5
            elif rest.startswith("\\S\\"):
                out.append(chr(ord(s[i + 3]) + 128))
                i += 4
            elif re.match(r"\\P[A-I]\\", rest):
                i += 4   # a code page switch: \S\ is read as ISO 8859-1 regardless
            else:
                out.append("\\")
                i += 1


def parse_step(text):
    """Parse a whole ISO 10303-21 file. Raises StepError (with a line number) on malformed input."""
    if not isinstance(text, str):
        raise StepError("STEP: the file is text")
    r = _Reader(text)

    def word(w):
        if r.keyword() != w:
            r.fail("expected " + w)

    word("ISO-10303-21")
    r.eat(";")
    word("HEADER")
    r.eat(";")
    header = []
    while True:
        r.ws()
        if re.match(r"ENDSEC\b", text[r.i:r.i + 7], re.I):
            break
        header.append(r.record())
        r.eat(";")
    word("ENDSEC")
    r.eat(";")
    word("DATA")
    if r.peek() == "(":
        r.list()   # DATA(name, schemas): not retained
    r.eat(";")
    entities, by_id = [], {}
    while r.peek() == "#":
        m = _REF.match(text, r.i)
        if not m:
            r.fail("bad instance name")
        r.i = m.end()
        r.eat("=")
        eid = int(m.group(1))
        if r.peek() == "(":
            r.i += 1
            parts = []
            while r.peek() != ")":
                parts.append(r.record())
            r.i += 1
            e = Entity(eid, "", [], parts)
        else:
            rec = r.record()
            e = Entity(eid, rec.type, rec.args)
        r.eat(";")
        if eid in by_id:
            r.fail("duplicate #%d" % eid)
        entities.append(e)
        by_id[eid] = e
    word("ENDSEC")
    r.eat(";")
    word("END-ISO-10303-21")
    r.eat(";")
    return StepFile(header, entities, by_id)


def schema_of(file):
    """The schema id from FILE_SCHEMA, e.g. 'IFC4X3_ADD2'."""
    for h in file.header:
        if h.type == "FILE_SCHEMA" and h.args and isinstance(h.args[0], list) and h.args[0] \
                and isinstance(h.args[0][0], str):
            return h.args[0][0]
    return None


def entities_by_type(file, type_):
    t = type_.upper()
    return [e for e in file.entities if e.type == t]


def _refs_in(v):
    if isinstance(v, list):
        return [i for x in v for i in _refs_in(x)]
    if isinstance(v, Ref):
        return [v.id]
    return []


def inverse_index(file):
    """id -> the entities whose arguments reference it (each referrer once, file order). Cached."""
    if file._inverse is not None:
        return file._inverse
    inv = {}

    def walk(v, frm, seen):
        if isinstance(v, list):
            for x in v:
                walk(x, frm, seen)
        elif isinstance(v, Ref):
            if v.id not in seen:
                seen.add(v.id)
                inv.setdefault(v.id, []).append(frm)
        elif isinstance(v, Typed):
            walk(v.value, frm, seen)

    for e in file.entities:
        seen = set()
        for a in e.args:
            walk(a, e, seen)
        for p in e.complex or ():
            for a in p.args:
                walk(a, e, seen)
    file._inverse = inv
    return inv


def deref(file, v):
    return file.by_id.get(v.id) if isinstance(v, Ref) else None


def _arg(e, i):
    return e.args[i] if 0 <= i < len(e.args) else None


def referrers(file, eid, type_, index):
    """Referrers of `eid` of one type whose argument `index` points at it."""
    return [r for r in inverse_index(file).get(eid, ()) if r.type == type_ and eid in _refs_in(_arg(r, index))]


def unwrap(v):
    """A plain value: typed values unwrapped, reals as numbers, enums as strings (.T./.F. booleans)."""
    if v is None or v is DERIVED:
        return None
    if isinstance(v, (str, int)):
        return v
    if isinstance(v, list):
        return [unwrap(x) for x in v]
    if isinstance(v, Real):
        return v.value
    if isinstance(v, Enum):
        return {"T": True, "F": False, "U": "UNKNOWN"}.get(v.value, v.value)
    if isinstance(v, Typed):
        return unwrap(v.value)
    if isinstance(v, Ref):
        return {"ref": v.id}
    if isinstance(v, Binary):
        return v.value
    return None


_TYPE_OBJECT = re.compile(r"TYPE$|^IFCTYPE")


def is_type_object(type_):
    """IfcTypeObject and its subtypes, recognised by name (IFC2X3 / IFC4 / IFC4X3_ADD2)."""
    return type_ != "IFCRELDEFINESBYTYPE" and bool(_TYPE_OBJECT.search(type_) or re.match(r"^IFC(DOOR|WINDOW)STYLE$", type_))


def _property_value(file, p):
    """{value, measure?, unit?} of one IfcProperty* / IfcQuantity* (as step.ts propertyValue)."""
    a = p.args

    def measured(v, unit_at):
        out = {"value": unwrap(v)}
        if isinstance(v, Typed):
            out["measure"] = v.type
        unit = deref(file, _arg(p, unit_at)) if unit_at >= 0 else None
        if unit:
            out["unit"] = unit
        return out

    if p.type == "IFCPROPERTYSINGLEVALUE":
        return measured(_arg(p, 2), 3)
    if p.type in ("IFCPROPERTYLISTVALUE", "IFCPROPERTYENUMERATEDVALUE"):
        return measured(_arg(p, 2), 3 if p.type == "IFCPROPERTYLISTVALUE" else -1)
    if p.type == "IFCPROPERTYBOUNDEDVALUE":
        out = {"value": {"UpperBoundValue": unwrap(_arg(p, 2)), "LowerBoundValue": unwrap(_arg(p, 3)),
                         "SetPointValue": unwrap(_arg(p, 5))}}
        unit = deref(file, _arg(p, 4))
        if unit:
            out["unit"] = unit
        return out
    if p.type == "IFCPROPERTYREFERENCEVALUE":
        return {"value": unwrap(_arg(p, 3))}
    if p.type.startswith("IFCQUANTITY"):
        return measured(_arg(p, 3), 2)
    return {"value": unwrap(a[2] if len(a) > 2 else None)}


def _definition_props(file, d, detail):
    out = {}
    lst = _arg(d, 5) if d.type == "IFCELEMENTQUANTITY" else _arg(d, 4)
    for pid in _refs_in(lst):
        p = file.by_id.get(pid)
        if not p or not isinstance(_arg(p, 0), str):
            continue
        if p.type == "IFCCOMPLEXPROPERTY":
            out[p.args[0]] = _definition_props(file, Entity(p.id, p.type, [None, None, None, None, _arg(p, 3)]), detail)
            continue
        v = _property_value(file, p)
        out[p.args[0]] = v if detail else v["value"]
    return out


def get_psets(file, entity, detail=False):
    """Property and quantity sets, merged the way IfcOpenShell's util.element.get_psets does: the
    type's HasPropertySets first, then the occurrence's IfcRelDefinesByProperties on top."""
    out = {}

    def add(d):
        if d and isinstance(_arg(d, 2), str):
            out.setdefault(d.args[2], {}).update(_definition_props(file, d, detail))

    if is_type_object(entity.type):
        for i in _refs_in(_arg(entity, 5)):
            add(file.by_id.get(i))
        return out
    for rel in referrers(file, entity.id, "IFCRELDEFINESBYTYPE", 4):
        t = deref(file, _arg(rel, 5))
        if t:
            out.update(get_psets(file, t, detail))
    for rel in referrers(file, entity.id, "IFCRELDEFINESBYPROPERTIES", 4):
        for i in _refs_in(_arg(rel, 5)):
            add(file.by_id.get(i))
    return out


def ports(file, element):
    """The IfcDistributionPorts nested under an element (IfcRelNests, in order), plus IFC2X3's
    IfcRelConnectsPortToElement."""
    out = []
    for rel in referrers(file, element.id, "IFCRELNESTS", 4):
        for i in _refs_in(_arg(rel, 5)):
            p = file.by_id.get(i)
            if p and p.type == "IFCDISTRIBUTIONPORT":
                out.append(p)
    for rel in referrers(file, element.id, "IFCRELCONNECTSPORTTOELEMENT", 5):
        p = deref(file, _arg(rel, 4))
        if p:
            out.append(p)
    return out


def connections(file):
    """Every IfcRelConnectsPorts as {rel, relating, related, realizing}."""
    return [{"rel": r, "relating": deref(file, _arg(r, 4)), "related": deref(file, _arg(r, 5)),
             "realizing": deref(file, _arg(r, 6))} for r in entities_by_type(file, "IfcRelConnectsPorts")]
