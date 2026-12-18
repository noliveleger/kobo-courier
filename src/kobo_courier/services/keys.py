from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from kobo_courier.api.kpi import KpiClient
from kobo_courier.crypto import normalize_public_key
from kobo_courier.exceptions import CourierError, KeyChangedError, KeyMismatchError
from kobo_courier.keys import KeyStore, RegisteredKey, get_fingerprint
from kobo_courier.services.encrypt import get_public_keys, get_settings


@dataclass(frozen=True)
class KeyChange:
    """
    A project whose form was encrypted with registered keys, and is now encrypted
    with another key, or not at all.

    Whoever can change the form chooses who can read the data: Collect and Enketo
    encrypt it with the public key of the form, and tell nobody when it changes.
    """

    asset_uid: str
    project_name: str
    previous_keys: list[RegisteredKey]
    # `None` when the form is not encrypted anymore
    public_key: str | None

    def __str__(self) -> str:
        previous_keys = ', '.join(
            f'{key.name} ({key.fingerprint})' for key in self.previous_keys
        )
        if self.public_key:
            change = (
                'is now encrypted with a key that is not registered '
                f'({get_fingerprint(self.public_key)}): only that key can read the '
                'new submissions'
            )
        else:
            change = (
                'is not encrypted anymore: the new submissions reach the server as '
                'they are'
            )
        return (
            f'The form of the project {self.project_name!r} {change}. It was '
            f'encrypted with {previous_keys}. If nobody you know changed it, someone '
            'who has access to the account did'
        )

    def to_error(self) -> KeyChangedError:
        return KeyChangedError(
            str(self),
            self.asset_uid,
            [key.name for key in self.previous_keys],
            is_encrypted=bool(self.public_key),
        )


def add_project_key(
    client: KpiClient,
    key_store: KeyStore,
    asset_uid: str,
    path: Path,
    name: str | None = None,
    passphrase: str | None = None,
    must_be_current: bool = False,
) -> tuple[RegisteredKey, str]:
    """
    Register the private key of a project, and return it with the name of the
    project. Any other key is refused, even a previous one if `must_be_current`.
    """

    asset = client.get_asset(asset_uid)
    project_name = asset['name']
    if must_be_current:
        public_key = get_deployed_public_key(client, asset)
        public_keys = [public_key] if public_key else []
    else:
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


def check_key_change(
    key_store: KeyStore, project_url: str, project_name: str, public_key: str | None
) -> None:
    """
    Raise an error if data would be encrypted with `public_key` for a project whose
    key changed.
    """

    if change := find_key_change(key_store, project_url, project_name, public_key):
        raise change.to_error()


def find_key_change(
    key_store: KeyStore, project_url: str, project_name: str, public_key: str | None
) -> KeyChange | None:
    """
    Tell whether the form of a project that used registered keys now has
    `public_key`, which is not one of them.

    A project uses a key once it was encrypted, downloaded or sent to with it, see
    `KeyStore.link()`. If its key changes on purpose, registering the new one, or
    forgetting that the project used the old one, ends the warning.
    """

    if public_key and key_store.find(public_key):
        return None
    previous_keys = [key for key in key_store.get_all() if project_url in key.projects]
    if not previous_keys:
        return None
    return KeyChange(
        asset_uid=project_url.rsplit('/', 1)[-1],
        project_name=project_name,
        previous_keys=previous_keys,
        public_key=public_key,
    )


def find_key_changes(
    client: KpiClient, key_store: KeyStore, assets: Iterable[dict]
) -> dict[str, KeyChange]:
    """
    Return the projects whose key changed, by uid. Only the projects that used a
    registered key are asked for their form.
    """

    linked_urls = {url for key in key_store.get_all() for url in key.projects}
    changes = {}
    for asset in assets:
        project_url = f'{client.url}/{asset["uid"]}'
        if project_url not in linked_urls or not asset['has_deployment']:
            continue
        public_key = get_deployed_public_key(client, asset)
        if change := find_key_change(key_store, project_url, asset['name'], public_key):
            changes[asset['uid']] = change
    return changes


def get_deployed_public_key(client: KpiClient, asset: dict) -> str | None:
    """
    Return the public key of the deployed form, the one that Collect and Enketo
    use, which may not be the one of the current form.
    """

    if not asset['deployment__encrypted']:
        return None
    version = client.get_version(asset['uid'], asset['deployed_version_id'])
    public_key = get_settings(version).get('public_key')
    return normalize_public_key(public_key) if public_key else None
