# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The Big Picture read out of its IFC — the group tree checked, the sheet projected.

big-picture@2 files the sheet as the CAD's schematic IFC (EDITORS.CAD.Like.audio
src/io/bigPicture/bigPictureIfc.ts → src/io/ifc/schematicIfc.ts, IFC-CORE-DELTAS
cad-6). This module reads that file back far enough to do two things, stdlib only
(the STEP reader is osapi/step.py):

  ifc_problems(text)   everything wrong with it as a filed sheet: not STEP, not
                       IFC4X3_ADD2, not one IfcProject, not the CAD's session
                       (APK_CadSession.Schema), and the group tree ON THE IFC — an
                       occurrence held by two groups (IfcRelAssignsToGroup from an
                       IfcGroup, IfcRelAggregates from an IfcElementAssembly, each
                       carrying APK_SchematicGroup), a group with two parents, a
                       group inside itself.
  sheet_from_ifc(f)    the sheet in big-picture@1's JSON shape {placements,
                       connectors, groups, next*Id} — what v1's read-only route
                       and the work orders (osapi/work_orders.py) read. The same
                       projection as schematicIfc.ts readSchematic, minus the
                       layout-only fields nothing on the server reads (sizes).

The IfcDistributionSystems the writer derives from port SystemTypes also use
IfcRelAssignsToGroup; they carry no APK_SchematicGroup and are not part of the
group tree.
"""

import json

from osapi import step

IFC_SCHEMA = 'IFC4X3_ADD2'
#: APK_CadSession.Schema of a file the CAD wrote (exportIfc.ts CAD_IFC_SCHEMA).
CAD_IFC_SCHEMA = 'cad.like.audio/session-ifc@1'
#: The session version from which every number is mm (docUnits.ts SESSION_MM_VERSION).
SESSION_MM_VERSION = 2
MM_PER_UNIT = {'mm': 1.0, 'cm': 10.0, 'm': 1000.0, 'in': 25.4, 'ft': 304.8}


def _own_sets(file, name):
    """(entity, props) for every entity an IfcRelDefinesByProperties gives the set `name`, in file order."""
    out, seen = [], set()
    for rel in step.entities_by_type(file, 'IFCRELDEFINESBYPROPERTIES'):
        pset = step.deref(file, step._arg(rel, 5))
        if not pset or step._arg(pset, 2) != name:
            continue
        props = step._definition_props(file, pset, False)
        for ref in step._refs_in(step._arg(rel, 4)):
            e = file.by_id.get(ref)
            if e is not None and e.id not in seen:
                seen.add(e.id)
                out.append((e, props))
    return sorted(out, key=lambda x: x[0].id)


def _coords(file, v):
    p = step.deref(file, v)
    if not p or p.type != 'IFCCARTESIANPOINT' or not isinstance(step._arg(p, 0), list):
        return None
    c = [step.unwrap(x) for x in p.args[0]]
    return (c[0], c[1]) if len(c) >= 2 and all(isinstance(x, (int, float)) for x in c[:2]) else None


def _placed(file, product):
    """The translation of a product's IfcLocalPlacement chain, in the file's units (mm)."""
    x = y = 0.0
    pl = step.deref(file, step._arg(product, 5))
    for _ in range(32):
        if not pl or pl.type != 'IFCLOCALPLACEMENT':
            break
        ax = step.deref(file, step._arg(pl, 1))
        c = _coords(file, step._arg(ax, 0)) if ax else None
        if c:
            x += c[0]
            y += c[1]
        pl = step.deref(file, step._arg(pl, 0))
    return x, y


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _parse(text):
    """(file, problems): the parsed STEP file, or None and why not."""
    if not isinstance(text, str) or not text.strip():
        return None, ['ifc must be the STEP text of the sheet']
    try:
        file = step.parse_step(text)
    except step.StepError as err:
        return None, [f'not a STEP file — {err}']
    schema = step.schema_of(file)
    if schema != IFC_SCHEMA:
        return None, [f'FILE_SCHEMA is {schema or "missing"}, not {IFC_SCHEMA}']
    projects = step.entities_by_type(file, 'IFCPROJECT')
    if len(projects) != 1:
        return None, [f'an IFC file has exactly one IfcProject; this one has {len(projects)}']
    return file, []


def _session(file):
    """(native schematic dict, units factor) from the project's APK_CadSession, or a problem."""
    project = step.entities_by_type(file, 'IFCPROJECT')[0]
    cad = step.get_psets(file, project).get('APK_CadSession') or {}
    if cad.get('Schema') != CAD_IFC_SCHEMA:
        return None, None, ('the IfcProject carries no APK_CadSession of '
                            f'{CAD_IFC_SCHEMA} — the Big Picture is filed by CAD.Like.audio')
    try:
        native = json.loads(str(cad.get('Native') or '{}'))
    except ValueError:
        return None, None, 'APK_CadSession.Native is not JSON'
    if not isinstance(native, dict):
        return None, None, 'APK_CadSession.Native is not an object'
    version = native.get('version') or 1
    units = str(cad.get('Units') or 'mm')
    factor = 1.0 if version >= SESSION_MM_VERSION else MM_PER_UNIT.get(units, 1.0)
    schematic = native.get('schematic')
    return (schematic if isinstance(schematic, dict) else {}), factor, None


def _tree(file):
    """The schematic groups and who holds what, straight off the relationships.

    Returns (groups: {entity id: (entity, APK_SchematicGroup props)},
             holders: [(holder entity id, relationship kind, [held entity ids])])."""
    groups = {e.id: (e, p) for e, p in _own_sets(file, 'APK_SchematicGroup')}
    holders = []
    for rel in step.entities_by_type(file, 'IFCRELAGGREGATES'):
        owner = step._arg(rel, 4)
        if isinstance(owner, step.Ref) and owner.id in groups:
            holders.append((owner.id, 'IfcRelAggregates', step._refs_in(step._arg(rel, 5))))
    for rel in step.entities_by_type(file, 'IFCRELASSIGNSTOGROUP'):
        owner = step._arg(rel, 6)
        if isinstance(owner, step.Ref) and owner.id in groups:
            holders.append((owner.id, 'IfcRelAssignsToGroup', step._refs_in(step._arg(rel, 4))))
    return groups, holders


def _tree_problems(file):
    """The group-tree invariants, stated on the IFC rather than on a JSON projection of it."""
    problems = []
    groups, holders = _tree(file)
    occurrences = {e.id: p for e, p in _own_sets(file, 'APK_Placement')}

    def gname(eid):
        e, p = groups[eid]
        return f"group {p.get('GroupId', '#%d' % eid)} ({step._arg(e, 2) or 'unnamed'})"

    def pname(eid):
        return f"placement {occurrences[eid].get('PlacementId', '#%d' % eid)}"

    owner_of, parent_of = {}, {}
    for holder, kind, held in holders:
        for eid in held:
            if eid in groups:
                if eid in parent_of and parent_of[eid] != holder:
                    problems.append(f'{gname(eid)} is inside {gname(parent_of[eid])} and {gname(holder)} '
                                    f'({kind}) — a group has at most one parent')
                else:
                    parent_of[eid] = holder
            elif eid in occurrences:
                if eid in owner_of and owner_of[eid] != holder:
                    problems.append(f'{pname(eid)} is held by {gname(owner_of[eid])} and {gname(holder)} '
                                    f'({kind}) — an occurrence has one IfcRelAssignsToGroup or '
                                    'IfcRelAggregates owner at most')
                else:
                    owner_of[eid] = holder
    for eid in groups:
        walk, seen = eid, 0
        while walk in parent_of:
            walk = parent_of[walk]
            seen += 1
            if walk == eid or seen > len(groups):
                problems.append(f'{gname(eid)} is inside itself, by way of its own children')
                break
    return problems


def sheet_from_ifc(file):
    """The sheet in big-picture@1's shape, from a parsed file the CAD wrote (see the module doc)."""
    native, factor, problem = _session(file)
    if problem:
        raise ValueError(problem)
    u = (lambda v: v / factor) if factor != 1.0 else (lambda v: v)
    inv = step.inverse_index(file)

    # ---- placements: every occurrence carrying APK_Placement
    by_entity, generic = {}, {}
    for e, p in _own_sets(file, 'APK_Placement'):
        pid = _num(p.get('PlacementId'))
        if pid is None:
            continue
        by_entity[e.id] = pid
        definition = p.get('DefinitionId')
        if definition is None:
            part = (step.get_psets(file, e).get('APK_Part') or {}).get('PartId')
            definition = f'bim.{part}' if part else None
        if definition is None:
            continue
        x, y = _placed(file, e)
        bp = {'id': pid, 'definitionId': str(definition), 'at': {'x': u(x), 'y': u(y)},
              'layerId': str(p.get('Layer') if p.get('Layer') is not None else '0')}
        for key, prop in (('rotation', 'Rotation'), ('scale', 'Scale'), ('mirrorOf', 'MirrorOf')):
            if p.get(prop) is not None:
                bp[key] = p[prop]
        for key, prop in (('refdes', 'Refdes'), ('hostKey', 'HostKey'), ('hostHash', 'HostHash'),
                          ('hostRef', 'HostRef'), ('resource', 'Resource')):
            if p.get(prop) is not None:
                bp[key] = str(p[prop])
        for key, prop in (('portLabels', 'PortLabels'), ('portals', 'Portals'), ('bimRef', 'BimRef')):
            if p.get(prop) is not None:
                try:
                    bp[key] = json.loads(str(p[prop]))
                except ValueError:
                    pass
        own = step.get_psets(file, e)
        serial = (own.get('Pset_ManufacturerOccurrence') or {}).get('SerialNumber')
        if serial is not None:
            bp['serial'] = str(serial)
        mac = p.get('Mac') if p.get('Mac') is not None else (own.get('APK_Identity') or {}).get('MacAddress')
        if mac is not None:
            bp['mac'] = str(mac)
        if p.get('MountingHeight') is not None:
            bp['z_mm'] = p['MountingHeight']
        if p.get('MountedOnEdge') is not None:
            bp['mountedOn'] = {'edgeId': p['MountedOnEdge']}
        if p.get('Extra') is not None:
            try:
                extra = json.loads(str(p['Extra']))
                if isinstance(extra, dict):
                    bp.update({k: v for k, v in extra.items() if k not in bp})
            except ValueError:
                pass
        generic[pid] = bp
    order = native.get('placements')
    placements = []
    if isinstance(order, list):
        for item in order:
            if isinstance(item, dict) and 'ifc' in item:
                if item['ifc'] in generic:
                    placements.append(generic[item['ifc']])
            elif isinstance(item, dict):
                placements.append(item)
    else:
        placements = [generic[k] for k in sorted(generic)]

    # ---- connectors: each wire, its ends from the IfcRelConnectsPorts it names
    def end_of(port):
        if not port:
            return None
        host = None
        for rel in inv.get(port.id, ()):
            if rel.type == 'IFCRELNESTS' and port.id in step._refs_in(step._arg(rel, 5)):
                owner = step._arg(rel, 4)
                host = by_entity.get(owner.id) if isinstance(owner, step.Ref) else None
                break
        pid = (step.get_psets(file, port).get('APK_SchematicPort') or {}).get('PortId')
        return {'placementId': host, 'portId': str(pid)} if host is not None and pid is not None else None

    connection = {r.args[0]: r for r in step.entities_by_type(file, 'IFCRELCONNECTSPORTS')
                  if isinstance(step._arg(r, 0), str)}
    if isinstance(native.get('connectors'), list):
        connectors = native['connectors']
    else:
        connectors = []
        for wire, w in _own_sets(file, 'APK_SchematicWire'):
            rel = connection.get(w.get('Connection')) if isinstance(w.get('Connection'), str) else None
            if rel is not None:
                relating = end_of(step.deref(file, step._arg(rel, 4)))
                related = end_of(step.deref(file, step._arg(rel, 5)))
                if not relating or not related:
                    continue
                frm, to = (related, relating) if w.get('Reversed') is True else (relating, related)
            else:
                frm = {'placementId': w.get('FromPlacement'), 'portId': str(w.get('FromPort'))}
                to = {'placementId': w.get('ToPlacement'), 'portId': str(w.get('ToPort'))}
            c = {'id': w.get('ConnectorId'), 'from': frm, 'to': to,
                 'layerId': str(w.get('Layer') if w.get('Layer') is not None else '0')}
            n = _num(w.get('RoutePoints'))
            if n is not None:
                pts = []
                shape = step.deref(file, step._arg(wire, 6))
                for rep in step._refs_in(step._arg(shape, 2)) if shape else []:
                    r = file.by_id.get(rep)
                    for item in step._refs_in(step._arg(r, 3)) if r else []:
                        poly = file.by_id.get(item)
                        if poly and poly.type == 'IFCPOLYLINE' and not pts:
                            pts = [xy for xy in (_coords(file, q) for q in poly.args[0]) if xy]
                c['route'] = [{'x': u(x), 'y': u(y)} for x, y in pts[:int(n)]]
            if w.get('Label') is not None:
                c['label'] = str(w['Label'])
            if w.get('HostKey') is not None:
                c['hostKey'] = str(w['HostKey'])
            connectors.append(c)

    # ---- groups: APK_SchematicGroup, members and children from the relationships
    if isinstance(native.get('groups'), list):
        groups_out = native['groups']
    else:
        groups_out = []
        groups, holders = _tree(file)
        by_group = {}
        for eid, (e, s) in sorted(groups.items()):
            lay = step.get_psets(file, e).get('APK_SchematicLayout') or {}
            g = {'id': s.get('GroupId'), 'name': str(step._arg(e, 2) or ''), 'children': [], 'members': [],
                 'layerId': str(s.get('Layer') if s.get('Layer') is not None else '0')}
            if s.get('SourceKind') is not None or s.get('SourceId') is not None:
                g['source'] = {'kind': str(s.get('SourceKind') or ''), 'id': str(s.get('SourceId') or '')}
            if s.get('HostKey') is not None:
                g['hostKey'] = str(s['HostKey'])
            for key, prop in (('pad', 'Pad'), ('collapsed', 'Collapsed'), ('labelWidth', 'LabelWidth')):
                if lay.get(prop) is not None:
                    g[key] = lay[prop]
            by_group[eid] = g
            groups_out.append(g)
        # aggregates first, then group assignments — the order readSchematic fills them in
        for kind in ('IfcRelAggregates', 'IfcRelAssignsToGroup'):
            for holder, k, held in holders:
                if k != kind:
                    continue
                for eid in held:
                    if eid in by_group:
                        by_group[holder]['children'].append(by_group[eid]['id'])
                    elif eid in by_entity:
                        by_group[holder]['members'].append(by_entity[eid])

    sheet = {'placements': placements, 'connectors': connectors, 'groups': groups_out,
             'nextPlacementId': native.get('nextPlacementId', 1),
             'nextConnectorId': native.get('nextConnectorId', 1)}
    if native.get('nextGroupId') is not None:
        sheet['nextGroupId'] = native['nextGroupId']
    return sheet


def read_ifc(text):
    """(sheet, problems): the sheet projected from the STEP text, and everything wrong with it as IFC.

    `sheet` is None when the file cannot be read as the CAD's session at all."""
    file, problems = _parse(text)
    if file is None:
        return None, problems
    _native, _factor, problem = _session(file)
    if problem:
        return None, [problem]
    problems = _tree_problems(file)
    return sheet_from_ifc(file), problems
