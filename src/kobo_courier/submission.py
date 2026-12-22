import re
import unicodedata
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from kobo_courier.constants import VERSION_FIELD_RE
from kobo_courier.exceptions import SubmissionError
from kobo_courier.xml import get_child, get_child_text, get_local_name, parse_xml


@dataclass(frozen=True)
class OutgoingSubmission:
    """
    A submission to send, wherever it comes from.
    """

    # What the reports call it
    name: str
    # Folder of `submission.xml` and the other files
    directory: Path
    # `{local name: name in the submission}`
    files: dict[str, str]
    is_encrypted: bool
    # What the original server knows, if it comes from one
    root_uuid: str | None = None
    submission_date: str | None = None
    # Files that could not be downloaded or exported
    missing_files: list[str] = field(default_factory=list)
    # It changes each time that the submission is edited
    uuid: str = ''
    # The one that the project has and that this one replaces, for an edit
    replaced_uuid: str | None = None
    # Not finalized in Enketo
    is_draft: bool = False


class SubmissionXml:
    """
    The data of a submission, to be adapted to another project.

    The data itself is never changed, only what tells which project,
    which version of the form and which submission they belong to.
    """

    def __init__(self, xml: bytes):
        try:
            self._root = parse_xml(xml)
        except etree.XMLSyntaxError as e:
            raise SubmissionError(f'submission.xml cannot be read: {e}') from e

    def __bytes__(self) -> bytes:
        return etree.tostring(self._root, encoding='utf-8', xml_declaration=True)

    @property
    def form_id(self) -> str | None:
        return self._root.get('id')

    @property
    def instance_id(self) -> str | None:
        return get_child_text(self._root, 'meta', 'instanceID') or self._root.get(
            'instanceID'
        )

    @property
    def deprecated_uuid(self) -> str | None:
        """
        The uuid of the version that this one replaced, for an edit.
        """

        uuid = get_child_text(self._root, 'meta', 'deprecatedID')
        return uuid and uuid.removeprefix('uuid:')

    @property
    def root_uuid(self) -> str | None:
        """
        The uuid before the first edit, or the current one if the XML does not tell.
        """

        uuid = get_child_text(self._root, 'meta', 'rootUuid') or self.instance_id
        return uuid and uuid.removeprefix('uuid:')

    def fix_uuids(self, root_uuid: str | None) -> bool:
        """
        Make a new submission of one that was edited, since its history cannot be
        sent: it takes back the uuid it had before its first edit.

        `root_uuid` is that uuid according to the server, for a submission whose
        XML does not hold it. Return whether it is known.
        """

        meta = get_child(self._root, 'meta')
        if not self.instance_id and root_uuid:
            # Very old submissions have none
            if meta is None:
                meta = _add_child(self._root, 'meta')
            _set_child_text(meta, 'instanceID', f'uuid:{root_uuid}')
        if meta is None or (deprecated_id := get_child(meta, 'deprecatedID')) is None:
            return True

        _remove(deprecated_id)
        if (root_uuid_node := get_child(meta, 'rootUuid')) is not None:
            root_uuid = (root_uuid_node.text or '').strip() or root_uuid
            _remove(root_uuid_node)
        if not root_uuid:
            return False
        _set_child_text(meta, 'instanceID', f'uuid:{root_uuid.removeprefix("uuid:")}')
        return True

    def get_file_paths(self, filenames: Collection[str]) -> dict[str, set[str]]:
        """
        Return the paths of the questions that each file is for.
        """

        paths = {_normalize(filename): set() for filename in filenames}
        for node in self._root.iter(etree.Element):
            if node.text and (text := _normalize(node.text.strip())) in paths:
                paths[text].add(self._get_path(node))
        return {filename: paths[_normalize(filename)] for filename in filenames}

    def get_form_versions(self) -> list[str]:
        """
        Return the versions that the data of an edited submission comes from,
        when there are several of them.
        """

        return (get_child_text(self._root, 'meta', 'formVersions') or '').split()

    def get_original_filename(self, filename: str) -> str:
        """
        Return the name that the data gives to a file. Old servers replaced the
        spaces and removed the special characters.
        """

        values = {
            node.text.strip() for node in self._root.iter(etree.Element) if node.text
        }
        if filename in values:
            return filename
        return next((v for v in values if _get_valid_filename(v) == filename), filename)

    def get_version_ids(self) -> list[str]:
        """
        Return the versions that the submission says it was collected with. Old
        forms may have several `__version__` questions, see kobotoolbox/kpi#1465.
        """

        return [node.text.strip() for node in self._iterate_versions()]

    def replace_versions(self, version_uids: dict[str, str]) -> None:
        """
        Name the versions as the other project does.
        """

        for node in self._iterate_versions():
            node.text = version_uids.get(node.text.strip(), node.text)
        if form_versions := self.get_form_versions():
            _set_child_text(
                get_child(self._root, 'meta'),
                'formVersions',
                ' '.join(version_uids[uid] for uid in form_versions),
            )

    def set_edit(self, root_uuid: str, replaced_uuid: str, uuid: str) -> None:
        """
        Make an edit of a submission that the project has already, whose current uuid
        there is `replaced_uuid`.
        """

        meta = get_child(self._root, 'meta')
        if meta is None:
            meta = _add_child(self._root, 'meta')
        _set_child_text(meta, 'instanceID', f'uuid:{uuid}')
        _set_child_text(meta, 'rootUuid', f'uuid:{root_uuid}')
        _set_child_text(meta, 'deprecatedID', f'uuid:{replaced_uuid}')

    def set_project(
        self, asset_uid: str, formhub_uuid: str, submission_date: str | None
    ) -> None:
        """
        Tell which project the submission is for.
        """

        if get_local_name(self._root) == self.form_id:
            self._root.tag = self._get_tag(asset_uid)
        self._root.set('id', asset_uid)
        # It names a version of the original form, in a format nobody reads
        self._root.attrib.pop('version', None)
        if submission_date:
            # Otherwise it would be the current date
            self._root.set('submissionDate', submission_date)

        formhub = get_child(self._root, 'formhub')
        if formhub is None:
            formhub = _add_child(self._root, 'formhub', position=0)
        _set_child_text(formhub, 'uuid', formhub_uuid)

    def set_version(self, version_uid: str) -> None:
        _set_child_text(self._root, '__version__', version_uid)

    def _get_path(self, node: etree._Element) -> str:
        names = [get_local_name(node)]
        names += [get_local_name(parent) for parent in node.iterancestors()]
        # Without the root
        return '/'.join(reversed(names[:-1]))

    def _get_tag(self, name: str) -> str:
        namespace = etree.QName(self._root).namespace
        return f'{{{namespace}}}{name}' if namespace else name

    def _iterate_versions(self) -> Iterator[etree._Element]:
        for node in self._root:
            name = get_local_name(node)
            if name and VERSION_FIELD_RE.fullmatch(name) and (node.text or '').strip():
                yield node


def _add_child(
    parent: etree._Element, name: str, position: int | None = None
) -> etree._Element:
    """
    Add a child to `parent`, in the same namespace.
    """

    namespace = etree.QName(parent).namespace
    child = etree.Element(f'{{{namespace}}}{name}' if namespace else name)
    parent.insert(len(parent) if position is None else position, child)
    return child


def _get_valid_filename(name: str) -> str:
    """
    Do the same as the function of Django of that name.
    """

    return re.sub(r'[^-\w.]', '', name.strip().replace(' ', '_'))


def _normalize(text: str) -> str:
    # macOS does not write accents like the other systems
    return unicodedata.normalize('NFC', text)


def _remove(node: etree._Element) -> None:
    # lxml would remove the text that follows the node too, but there is none but
    # white space in `meta`
    node.getparent().remove(node)


def _set_child_text(parent: etree._Element, name: str, text: str) -> None:
    child = get_child(parent, name)
    if child is None:
        child = _add_child(parent, name)
    child.text = text
