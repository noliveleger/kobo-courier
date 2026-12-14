import json
from pathlib import Path

from kobo_courier.constants import DEFAULT_THREADS
from kobo_courier.paths import CONFIG_LOCK, write_config_file


class ServerStore:
    """
    The settings of each server, whatever the account.

    A server is known by the address of KPI.
    """

    def __init__(self, config_dir: Path):
        self._path = config_dir / 'servers.json'

    def get_threads(self, kpi_url: str) -> int:
        """
        Return how many requests the server can take at the same time.
        """

        return self._load().get(kpi_url, {}).get('threads', DEFAULT_THREADS)

    def set_threads(self, kpi_url: str, threads: int) -> None:
        with CONFIG_LOCK:
            servers = self._load()
            servers[kpi_url] = {**servers.get(kpi_url, {}), 'threads': threads}
            write_config_file(self._path, servers)

    def _load(self) -> dict[str, dict]:
        try:
            return json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
