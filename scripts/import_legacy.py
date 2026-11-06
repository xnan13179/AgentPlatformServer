"""Read-only import of previous Agent history into the center. Originals remain untouched."""
import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tracegrid_server.config import Settings
from tracegrid_server.storage.database import Database


def import_runs(database, folder, agent_id, policy):
    count = 0
    for path in Path(folder).glob('*.json'):
        run = json.loads(path.read_text(encoding='utf-8-sig'))
        try:
            database.get('run', run['id'])
            continue
        except KeyError:
            pass
        source = copy.deepcopy(run)
        run.update(agentId=agent_id, siteId=policy['siteId'], siteName=policy['name'], networkId=policy['networkId'],
                   selectedAgentIds=[agent_id], dispatchState='archived', desiredStatus='paused', commandVersion=0,
                   legacySource={'agentId': agent_id, 'fileName': path.name}, legacySnapshot=source)
        if run['status'] == 'running':
            run.update(status='paused', error='旧执行器任务只读迁移；证据保留，请新建中心任务继续检查。')
        run['revision'] += 1
        database.put('run', run)
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--agent-id', required=True)
    args = parser.parse_args()
    settings = Settings.load()
    database = Database(settings.data_dir / 'control.db')
    try:
        count = import_runs(database, args.source, args.agent_id, settings.agents[args.agent_id])
        print('Imported historical tasks:', count, '(source files unchanged)')
    finally:
        database.close()


if __name__ == '__main__':
    main()
