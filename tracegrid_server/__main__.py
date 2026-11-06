from .config import Settings
from .storage.database import Database
from .model.responses import ResponsesModel
from .model.assistant import EvidenceAssistant
from .application.runtime import Runtime
from .transport.http import make_server


def main():
    settings = Settings.load()
    database = Database(settings.data_dir / 'control.db')
    runtime = Runtime(settings, database, EvidenceAssistant(ResponsesModel(settings)))
    server = make_server(settings, runtime)
    print(f'TraceGrid control center: {settings.host}:{settings.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        runtime.close()
        database.close()


if __name__ == '__main__':
    main()
