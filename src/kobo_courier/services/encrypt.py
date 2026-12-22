from pathlib import Path

from kobo_courier.access import get_encrypt_refusal
from kobo_courier.api.kpi import KpiClient
from kobo_courier.crypto import normalize_public_key
from kobo_courier.exceptions import CourierError


def create_encrypted_project(
    client: KpiClient,
    xlsform_path: Path,
    public_key: str,
    openrosa_url: str,
    name: str | None = None,
) -> dict:
    """
    Create a project from an XLSForm, then deploy it with `public_key`.
    """

    asset_uid = client.import_xlsform(xlsform_path)
    try:
        return encrypt_project(
            client,
            asset_uid,
            public_key,
            openrosa_url,
            name,
            default_name=xlsform_path.stem,
        )
    except CourierError as e:
        raise CourierError(
            f'{e}. The form was sent, but the project {asset_uid} is not ready: it is '
            'a draft in your account'
        ) from e


def encrypt_project(
    client: KpiClient,
    asset_uid: str,
    public_key: str,
    openrosa_url: str,
    name: str | None = None,
    default_name: str | None = None,
) -> dict:
    """
    Deploy a project so that its data is encrypted with `public_key`, and
    return it.

    The project must not have submissions: some would be encrypted, others not.
    """

    asset = client.get_asset(asset_uid)
    check_can_be_encrypted(client, asset)

    content = asset['content']
    settings = get_settings(asset)
    current_key = settings.get('public_key')
    if current_key and normalize_public_key(current_key) != normalize_public_key(
        public_key
    ):
        raise CourierError('This form is already encrypted with another key')

    content['settings'] = {
        **settings,
        'public_key': normalize_public_key(public_key),
        # Collect sends the data there. The one of the XLSForm is replaced, it
        # could belong to another server
        'submission_url': f'{openrosa_url}/submission',
    }
    changes = {'content': content}
    if new_name := name or (None if asset['name'] else default_name):
        changes['name'] = new_name

    had_deployment = asset['has_deployment']
    asset = client.update_asset(asset_uid, changes)
    client.deploy(asset, is_new=not had_deployment)

    asset = client.get_asset(asset_uid)
    if not asset.get('deployment__encrypted'):
        raise CourierError('The project is deployed, but the server did not encrypt it')
    return asset


def check_can_be_encrypted(client: KpiClient, asset: dict) -> None:
    if asset['asset_type'] != 'survey':
        raise CourierError('Only a project can be encrypted')
    if refusal := get_encrypt_refusal(asset, client.get_username()):
        raise CourierError(f'This project cannot be encrypted: {refusal}')
    # `deployment__submission_count` is a counter, which may be wrong
    if asset['has_deployment'] and (count := client.count_submissions(asset['uid'])):
        raise CourierError(
            f'This project already has {count} submissions, it cannot be encrypted '
            'anymore. Create another one from its XLSForm'
        )


def get_public_keys(client: KpiClient, asset_uid: str) -> list[str]:
    """
    Return every public key that a project was deployed with, most recent first.
    """

    public_keys = []
    for version in client.iterate_deployed_versions(asset_uid):
        settings = get_settings(client.get_version(asset_uid, version['uid']))
        if public_key := settings.get('public_key'):
            public_keys.append(normalize_public_key(public_key))
    return list(dict.fromkeys(public_keys))


def get_settings(asset: dict) -> dict:
    settings = (asset.get('content') or {}).get('settings') or {}
    # Very old forms hold a list
    if isinstance(settings, list):
        return settings[0] if settings else {}
    return settings
