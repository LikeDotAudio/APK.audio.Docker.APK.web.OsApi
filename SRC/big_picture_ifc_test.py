# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""big-picture@2: the sheet filed as IFC — the group tree checked on the IFC, projected back to v1.

The STEP under test is the CAD's own: contract/big-picture@2/samples.json, written
by EDITORS.CAD.Like.audio bigPictureContract.test.ts from its `$sheet`. The broken
files are that one with ONE relationship added — exactly what a second writer or a
hand edit would do to it.
"""

import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from osapi import step  # noqa: E402
from osapi.big_picture import validate_big_picture_ifc  # noqa: E402
from osapi.big_picture_ifc import read_ifc  # noqa: E402

SAMPLES = os.path.join(HERE, '..', '..', 'Softapps', 'EDITORS', 'EDITORS.CAD.Like.audio',
                       'contract', 'big-picture@2', 'samples.json')
BIM_READER = os.path.join(HERE, '..', '..', '..', 'POD.database', 'DATABASE.server.BIM', 'SRC')


@pytest.fixture(scope='module')
def samples():
    if not os.path.isfile(SAMPLES):
        pytest.skip('the CAD contract is not in this checkout')
    with open(SAMPLES, encoding='utf-8') as fh:
        return json.load(fh)


def _ids(text):
    """Entity ids by role: the sample's groups by name and occurrences by placement id."""
    f = step.parse_step(text)
    groups = {e.args[2]: e.id for e in f.entities if e.type in ('IFCGROUP', 'IFCELEMENTASSEMBLY')}
    occ = {}
    for rel in step.entities_by_type(f, 'IFCRELDEFINESBYPROPERTIES'):
        pset = step.deref(f, rel.args[5])
        if pset and pset.args[2] == 'APK_Placement':
            props = step._definition_props(f, pset, False)
            for ref in step._refs_in(rel.args[4]):
                occ[props['PlacementId']] = ref
    return groups, occ


def _with(text, line):
    """The file with one more entity instance at the end of DATA."""
    n = max(int(m) for m in re.findall(r'^#(\d+)=', text, re.M)) + 1
    head, tail = text.rsplit('ENDSEC;\nEND-ISO-10303-21;', 1)
    return f'{head}#{n}={line};\nENDSEC;\nEND-ISO-10303-21;{tail}'


def test_the_cad_sample_reads_back_as_its_sheet(samples):
    sheet, problems = validate_big_picture_ifc(samples['write']['ifc'])
    assert problems == []
    assert sheet == samples['$sheet']


def test_an_occurrence_in_two_groups_is_refused(samples):
    text = samples['write']['ifc']
    groups, occ = _ids(text)
    broken = _with(text, f"IFCRELASSIGNSTOGROUP('3xtraAssignmentGuid000',$,$,$,(#{occ[1]}),$,#{groups['Bench']})")
    _sheet, problems = validate_big_picture_ifc(broken)
    assert len(problems) == 1
    assert problems[0].startswith('placement 1 is held by group 1 (Rack A) and group 2 (Bench)')


def test_a_group_inside_itself_is_refused(samples):
    text = samples['write']['ifc']
    groups, _occ = _ids(text)
    broken = _with(text, f"IFCRELAGGREGATES('3xtraAggregatesGuid000',$,$,$,#{groups['Rack A']},(#{groups['Bench']}))")
    _sheet, problems = validate_big_picture_ifc(broken)
    assert any('is inside itself' in p for p in problems), problems


def test_a_group_with_two_parents_is_refused(samples):
    text = samples['write']['ifc']
    groups, _occ = _ids(text)
    # a third schematic group that also holds Rack A (Bench already does)
    second = _with(text, "IFCGROUP('3xtraGroupGuid000000000',$,'Other',$,$)")
    gid = max(int(m) for m in re.findall(r'^#(\d+)=', second, re.M))
    second = _with(second, f"IFCPROPERTYSINGLEVALUE('GroupId',$,IFCINTEGER(9),$)")
    pv = gid + 1
    second = _with(second, f"IFCPROPERTYSET('3xtraPsetGuid000000000',$,'APK_SchematicGroup',$,(#{pv}))")
    second = _with(second, f"IFCRELDEFINESBYPROPERTIES('3xtraDefinesGuid000000',$,$,$,(#{gid}),#{pv + 1})")
    second = _with(second, f"IFCRELASSIGNSTOGROUP('3xtraParentGuid0000001',$,$,$,(#{groups['Rack A']}),$,#{gid})")
    _sheet, problems = validate_big_picture_ifc(second)
    assert any('a group has at most one parent' in p for p in problems), problems


@pytest.mark.parametrize('text,why', [
    ('not step', 'not a STEP file'),
    ('', 'ifc must be the STEP text'),
    (None, 'ifc must be the STEP text'),
])
def test_what_is_not_an_ifc_file_says_so(text, why):
    sheet, problems = read_ifc(text)
    assert sheet is None and problems[0].startswith(why)


def test_another_schema_or_another_writer_is_refused(samples):
    text = samples['write']['ifc']
    _s, problems = read_ifc(text.replace("FILE_SCHEMA(('IFC4X3_ADD2'))", "FILE_SCHEMA(('IFC2X3'))"))
    assert problems == ['FILE_SCHEMA is IFC2X3, not IFC4X3_ADD2']
    _s, problems = read_ifc(text.replace("'cad.like.audio/session-ifc@1'", "'someone.else@1'"))
    assert 'APK_CadSession' in problems[0]


def test_the_step_copy_agrees_with_the_bim_servers_reader(samples):
    """osapi/step.py is a copy of DATABASE.server.BIM bim/ifc_read.py's reading half: same answers."""
    if not os.path.isfile(os.path.join(BIM_READER, 'bim', 'ifc_read.py')):
        pytest.skip('DATABASE.server.BIM is not beside this checkout')
    sys.path.insert(0, BIM_READER)
    try:
        from bim import ifc_read
    finally:
        sys.path.remove(BIM_READER)
    text = samples['write']['ifc']
    ours, theirs = step.parse_step(text), ifc_read.parse_step(text)
    assert [(e.id, e.type, repr(e.args)) for e in ours.entities] == \
           [(e.id, e.type, repr(e.args)) for e in theirs.entities]
    for e in ours.entities[:200]:
        assert step.get_psets(ours, e) == ifc_read.get_psets(theirs, theirs.by_id[e.id])
    with open(step.__file__, encoding='utf-8') as fh:
        mine = fh.read()
    with open(ifc_read.__file__, encoding='utf-8') as fh:
        source = fh.read()
    for name in ('parse_step', 'get_psets', 'inverse_index', 'unwrap', '_definition_props', 'referrers'):
        body = re.search(rf'^def {name}\(.*?(?=^def |\Z)', mine, re.S | re.M).group().rstrip()
        assert body in source, f'osapi/step.py {name}() differs from bim/ifc_read.py — copy it again'
