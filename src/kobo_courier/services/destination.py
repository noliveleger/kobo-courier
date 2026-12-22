import math
from collections.abc import Collection

from kobo_courier.access import get_push_refusal
from kobo_courier.api.constants import PAGE_SIZE, ROOT_UUIDS_PER_REQUEST
from kobo_courier.api.kpi import KpiClient, SubmissionSummary
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.crypto import load_public_key, normalize_public_key
from kobo_courier.exceptions import CourierError
from kobo_courier.form import get_media_paths, get_structure
from kobo_courier.services.encrypt import get_settings
from kobo_courier.storage import ProjectStore


class Destination:
    """
    The project that receives the submissions.
    """

    def __init__(self, kpi: KpiClient, openrosa: OpenRosaClient, asset_uid: str):
        self.kpi = kpi
        self.openrosa = openrosa
        self.asset_uid = asset_uid
        # How the local storage calls it
        self.key = f'{kpi.url}/{asset_uid}'
        self._contents: dict[str, dict] = {}
        self._version_uids: list[str] | None = None
        self.asset = kpi.get_asset(asset_uid)

    @property
    def deployed_version_uid(self) -> str:
        return self.asset['deployed_version_id']

    @property
    def form_settings(self) -> dict:
        """
        Return the settings of the deployed form, which may be older than the
        current one.
        """

        return get_settings({'content': self.get_content(self.deployed_version_uid)})

    @property
    def is_deployed(self) -> bool:
        return self.asset['has_deployment']

    @property
    def name(self) -> str:
        return self.asset['name']

    def check_can_receive(self, is_copy: bool = False) -> None:
        """
        Raise an error if the server would refuse the submissions.
        """

        username = self.kpi.get_username()
        if refusal := get_push_refusal(self.asset, username, is_copy):
            raise CourierError(
                f'The project {self.name!r} cannot receive submissions: {refusal}'
            )

    def deploy_version(self, content: dict) -> str:
        """
        Deploy a new version of the form and return its uid.
        """

        asset = self.kpi.update_asset(self.asset_uid, {'content': content})
        self.kpi.deploy(asset, is_new=not self.is_deployed)
        self.asset = self.kpi.get_asset(self.asset_uid)
        self._version_uids = None
        return self.deployed_version_uid

    def get_content(self, version_uid: str) -> dict:
        if version_uid not in self._contents:
            version = self.kpi.get_version(self.asset_uid, version_uid)
            self._contents[version_uid] = version['content']
        return self._contents[version_uid]

    def get_public_key(self) -> str | None:
        """
        Return the key that the data must be encrypted with, if any.
        """

        if not self.asset['deployment__encrypted']:
            return None
        public_key = normalize_public_key(self.form_settings['public_key'])
        # Fail before anything is sent
        load_public_key(public_key)
        return public_key

    def get_summaries(
        self, root_uuids: Collection[str]
    ) -> dict[str, SubmissionSummary]:
        """
        Return the summaries of the submissions of `root_uuids` that the project has,
        by root uuid. They are asked for, unless reading the whole list takes fewer
        requests.
        """

        if not root_uuids:
            return {}
        count = self.asset.get('deployment__submission_count')
        requests_count = math.ceil(len(root_uuids) / ROOT_UUIDS_PER_REQUEST)
        if count is not None and math.ceil(count / PAGE_SIZE) <= requests_count:
            summaries = self.kpi.iterate_submission_summaries(self.asset_uid)
        else:
            summaries = self.kpi.iterate_submission_summaries(
                self.asset_uid, root_uuids
            )
        return {s.root_uuid: s for s in summaries if s.root_uuid in root_uuids}

    def get_version_uids(self) -> list[str]:
        """
        Return the deployed versions, newest first.
        """

        if self._version_uids is None:
            self._version_uids = [
                version['uid']
                for version in self.kpi.iterate_deployed_versions(self.asset_uid)
            ]
        return self._version_uids


def get_dropped_files(
    file_paths: dict[str, set[str]], deployed_content: dict, collected_content: dict
) -> list[str]:
    """
    Return the files that the server deletes as soon as it receives them, because
    their question is neither in the deployed form nor in the version that the
    submission was collected with.

    See `get_soft_deleted_attachments()` in KPI.
    """

    media_paths = get_media_paths(deployed_content)
    if not media_paths:
        # It does not check anything then
        return []
    media_paths |= get_media_paths(collected_content)
    return [
        name
        for name, paths in file_paths.items()
        if not paths & media_paths and name != 'audit.csv'
    ]


def match_versions(store: ProjectStore, destination: Destination) -> dict[str, str]:
    """
    Return `{version uid: uid in the destination}`, newest first.

    Each server gives its own uids to the versions. The ones that were copied are
    known, the others are recognized by their content. A version that the
    destination does not have is left out.
    """

    copied_versions = store.get_copied_versions(destination.key)
    destination_uids = destination.get_version_uids()
    structures = {}
    version_uids = {}
    for version in store.get_versions():
        uid = version['uid']
        if uid in copied_versions:
            version_uids[uid] = copied_versions[uid]
            continue
        if not structures:
            # Several versions may have the same structure, the newest one wins
            for destination_uid in destination_uids:
                structures.setdefault(
                    get_structure(destination.get_content(destination_uid)),
                    destination_uid,
                )
        if destination_uid := structures.get(get_structure(version['content'])):
            version_uids[uid] = destination_uid
    return version_uids
