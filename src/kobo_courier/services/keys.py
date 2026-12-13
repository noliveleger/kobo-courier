from pathlib import Path

from kobo_courier.api.kpi import KpiClient
from kobo_courier.exceptions import CourierError, KeyMismatchError
from kobo_courier.keys import KeyStore, RegisteredKey, get_fingerprint
from kobo_courier.services.encrypt import get_public_keys


def add_project_key(
    client: KpiClient,
    key_store: KeyStore,
    asset_uid: str,
    path: Path,
    name: str | None = None,
    passphrase: str | None = None,
) -> tuple[RegisteredKey, str]:
    """
    Register the private key of a project, and return it with the name of the
    project. Any other key is refused.
    """

    project_name = client.get_asset(asset_uid)['name']
    public_keys = get_public_keys(client, asset_uid)
    if not public_keys:
        raise CourierError(f'The project {project_name!r} is not encrypted')

    # Checked against the current key of the project, or else a previous one
    for public_key in public_keys:
        try:
            key = key_store.add(path, name, passphrase, public_key)
        except KeyMismatchError:
            continue
        key_store.link(key.public_key, f'{client.url}/{asset_uid}', project_name)
        return key, project_name

    raise CourierError(
        f'{path} is not the key of the project {project_name!r} (expected: '
        f'{", ".join(map(get_fingerprint, public_keys))})'
    )
