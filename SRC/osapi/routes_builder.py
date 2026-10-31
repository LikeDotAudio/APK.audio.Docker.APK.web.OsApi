# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The automatic builder — declared tasks, jobs, `POST /api/builder/run`, and the
mission's cycle plan.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""


from osapi.builder import JOBS, load_tasks, mission_cycles, start_job
from osapi.routing import GET, POST


@GET.route('/api/builder/tasks')
def get_tasks(self, path, qs):
    return self.send_json({'tasks': load_tasks()})


@GET.route('/api/mission/cycles')
def get_mission_cycles(self, path, qs):
    return self.send_json(mission_cycles())


@GET.route('/api/builder/job')
def get_job(self, path, qs):
    job_id = (qs.get('id') or [''])[0]
    job = JOBS.get(job_id)
    if not job:
        return self.send_json({'error': f'no such job: {job_id}'}, 404)
    return self.send_json(job)


@GET.route('/api/builder/jobs')
def get_jobs(self, path, qs):
    return self.send_json({'jobs': [
        {k: v for k, v in job.items() if k != 'log'}
        for job in JOBS.values()]})


@POST.route('/api/builder/run')
def post_run(self, path, payload):
    task_id = payload.get('task')
    task = next((t for t in load_tasks() if t['id'] == task_id), None)
    if not task:
        return self.send_json({'error': f'unknown task: {task_id}'}, 404)
    return self.send_json(start_job(task))
