"""Durable episodes scoped to one Agent/address space. History is not fresh evidence."""
from ..application.operations import now


class EpisodeMemory:
    def __init__(self, database):
        self.db = database

    def recall(self, run, limit=3):
        keys = ('agentId', 'siteId', 'networkId')
        values = [value for value in self.db.all('episode') if value['id'] != run['id']
                  and all(value.get(key) == run.get(key) for key in keys)
                  and value.get('scope') == run['request']['scope']]
        return sorted(values, key=lambda value: value['observedAt'], reverse=True)[:limit]

    def remember(self, run):
        # Record bounded objective metadata, never arbitrary command output, secrets or model prose.
        self.db.put('episode', {'id': run['id'], 'observedAt': now(),
            **{key: run.get(key) for key in ('agentId', 'siteId', 'networkId', 'status')},
            'scope': run['request']['scope'], 'mode': run['request']['mode'],
            'evidenceCount': len(run.get('evidence', [])),
            'steps': [{'tool': step['tool'], 'status': run.get('stepResults', {}).get(step['id'], {}).get('status', 'not-run')}
                      for step in run.get('plan', {}).get('steps', [])],
            'note': '历史执行经验，仅供安排工具；不是当前网络事实或检查通过证据。'})
