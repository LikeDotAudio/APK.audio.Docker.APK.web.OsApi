# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Declared builder tasks, the jobs that run them, and the mission's cycle plan.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import os
import subprocess
import threading
import time

from osapi.context import OS_ROOT, REPO_ROOT, TASKS_FILE
import report  # noqa: E402 — every job line is a LogLine too (ROAD-3695)


# --------------------------------------------------------------------------
# Automatic builder
# --------------------------------------------------------------------------

def load_tasks():
    if not os.path.isfile(TASKS_FILE):
        return []
    try:
        with open(TASKS_FILE, 'r', encoding='utf-8') as fh:
            return json.load(fh).get('tasks', [])
    except (OSError, ValueError):
        return []


# --------------------------------------------------------------------------
# The mission's cycle plan — what Re-Cycle asks for, once a second
# --------------------------------------------------------------------------

MISSION_CYCLES_FILE = os.path.join(OS_ROOT, 'Missions', 'Re-Cycle', 'cycles.json')

# What a cycle is when nobody has said otherwise. A lane with no cadence is not
# an error -- it is a lane that has never been given one -- so it defaults to a
# two-minute G38.2 with no window and a five-minute deadline rather than being
# refused a listing.
CYCLE_DEFAULTS = {
    'cycle': 'G38.2',   # the probe word: must pass
    'every': 120,       # seconds between cycles
    'for': 0,           # seconds the soak lasts; 0 is until stopped
    'within': 300,      # seconds one run may take before it is a failure
    'armed': False,     # the mission is not asking for it yet
}

CYCLE_FIELDS = ('cycle', 'every', 'for', 'within', 'armed', 'note')

DEFAULT_FEED = 60       # F60 — one second per second


def mission_cycles():
    """The plan, with the task table folded in underneath it.

    Two of the three things that can define a cycle are files and are merged
    here; the third — the retained MQTT under
    APK.audio/System/Missions/Re-Cycle/ — is the room's live word and is applied
    by the display, because it arrives on the bus and not down this wire.

    Lowest to highest: the CYCLE_DEFAULTS above, then a task's own `recycle`
    block in builder.tasks.json (the factory cadence, wherever that task runs),
    then the entry in Missions/Re-Cycle/cycles.json (the mission overruling it).
    A field left out at one level falls through to the one below, so the mission
    can arm a lane without restating its cadence.

    Only declared task ids survive. An entry naming a task that is not in
    builder.tasks.json comes back as `unknown` rather than being dropped: a
    mission asking for a task that does not exist is a thing the bench needs to
    be shown, not a thing to hide.
    """
    tasks = {t['id']: t for t in load_tasks()}

    plan = {}
    speed = DEFAULT_FEED
    if os.path.isfile(MISSION_CYCLES_FILE):
        try:
            with open(MISSION_CYCLES_FILE, 'r', encoding='utf-8') as fh:
                document = json.load(fh)
            speed = document.get('speed') or DEFAULT_FEED
            for entry in document.get('cycles') or []:
                if entry.get('task'):
                    plan[entry['task']] = entry
        except (OSError, ValueError):
            pass

    cycles = []
    for task_id in list(plan) + [t for t in tasks if t not in plan]:
        task = tasks.get(task_id)
        declared = plan.get(task_id, {})
        # A task with neither a `recycle` block nor a mission entry is not part
        # of the plan at all — it is simply a task, and Re-Cycle lists it as a
        # lane that could be armed rather than one that is.
        factory = (task or {}).get('recycle') or {}
        if not declared and not factory:
            continue

        merged = dict(CYCLE_DEFAULTS)
        for field in CYCLE_FIELDS:
            if field in factory:
                merged[field] = factory[field]
        for field in CYCLE_FIELDS:
            if field in declared:
                merged[field] = declared[field]

        merged['task'] = task_id
        merged['label'] = (task or {}).get('label', task_id)
        merged['icon'] = (task or {}).get('icon', '\u267b\ufe0f')
        merged['stage'] = (task or {}).get('stage', '')
        merged['description'] = (task or {}).get('description', '')
        merged['confirm'] = bool((task or {}).get('confirm'))
        merged['unknown'] = task is None
        merged['source'] = ('mission' if declared and factory else
                            'mission' if declared else 'task')
        cycles.append(merged)

    return {'speed': speed, 'cycles': cycles,
            'file': os.path.relpath(MISSION_CYCLES_FILE, OS_ROOT)}


JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_SEQUENCE = [0]


def start_job(task):
    """Run one DECLARED task. Only tasks named in builder.tasks.json can run —
    the shell never gets to hand the server a command line of its own."""
    with JOBS_LOCK:
        JOB_SEQUENCE[0] += 1
        job_id = f'job-{JOB_SEQUENCE[0]}'
        JOBS[job_id] = {
            'id': job_id,
            'task': task['id'],
            'label': task.get('label', task['id']),
            'state': 'running',
            'started': time.time(),
            'finished': None,
            'exit_code': None,
            'log': [],
        }

    def run():
        job = JOBS[job_id]
        cwd = os.path.join(REPO_ROOT, task.get('cwd', '.'))
        job['log'].append(f'$ {" ".join(task["command"])}   (cwd: {task.get("cwd", ".")})')
        try:
            process = subprocess.Popen(
                task['command'], cwd=cwd, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in process.stdout:
                job['log'].append(line.rstrip('\n'))
                # The Jobs / Builder panes' twin, said once at the source (debug:
                # a compile is hundreds of lines), whoever is watching.
                report.log('debug', line.rstrip('\n') or '(blank)', subject=job_id, app='builder', echo=False)
                if len(job['log']) > 5000:
                    del job['log'][:1000]
            process.wait()
            job['exit_code'] = process.returncode
            job['state'] = 'ok' if process.returncode == 0 else 'failed'
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI verbatim
            job['log'].append(f'!! {exc}')
            job['state'] = 'failed'
            job['exit_code'] = -1
        job['finished'] = time.time()
        report.log('info' if job['state'] == 'ok' else 'error',
                   f"{job['label']}: {job['state']} (exit {job['exit_code']})", subject=job_id, app='builder',
                   code=None if job['state'] == 'ok' else 'job_failed', echo=False)

    threading.Thread(target=run, daemon=True).start()
    return JOBS[job_id]
