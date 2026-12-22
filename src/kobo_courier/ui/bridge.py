import functools
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import typer

from kobo_courier.access import (
    get_encrypt_refusal,
    get_pull_refusal,
    get_push_refusal,
    get_status,
)
from kobo_courier.accounts import (
    Account,
    AccountStore,
    check_token_owner,
    normalize_server_url,
)
from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.cancellation import Cancellation
from kobo_courier.constants import MAX_THREADS, PUBLIC_SERVERS
from kobo_courier.crypto import load_private_key, normalize_public_key
from kobo_courier.enketo import is_export, open_export
from kobo_courier.exceptions import (
    AccountError,
    ApiError,
    CancelledError,
    CourierError,
    KeyStoreError,
    MissingTokenError,
    PassphraseError,
    ProjectNotPulledError,
)
from kobo_courier.keys import KeyStore, RegisteredKey
from kobo_courier.parallel import RequestLimiter
from kobo_courier.servers import ServerStore
from kobo_courier.services.constants import ENCRYPTED_REFUSAL
from kobo_courier.services.decrypt import decrypt_project
from kobo_courier.services.destination import Destination
from kobo_courier.services.encrypt import (
    check_can_be_encrypted,
    create_encrypted_project,
    encrypt_project,
    get_settings,
)
from kobo_courier.services.keys import (
    add_project_key,
    check_key_change,
    find_key_changes,
)
from kobo_courier.services.pull import get_advanced_features, pull_project
from kobo_courier.services.push import (
    PushOptions,
    PushReport,
    check_final_key,
    check_source_key,
    create_copy,
    get_final_public_key,
    get_missing_versions,
    get_pending_entries,
    push_export,
    push_project,
    write_push_report,
)
from kobo_courier.services.statuses import get_pending_statuses
from kobo_courier.services.supplements import (
    get_nothing_to_send_reason,
    get_pending_supplements,
    get_supplements_refusal,
)
from kobo_courier.storage import ProjectStore
from kobo_courier.supplement import Kind
from kobo_courier.ui.constants import PROGRESS_INTERVAL, UNTITLED
from kobo_courier.xlsform import get_settings as get_xlsform_settings
from kobo_courier.xlsform import is_xlsform


def exposed(method: Callable) -> Callable:
    """
    Return the result of a method of the bridge as `{data: ...}`, or as
    `{error: ...}` when it fails for a reason that the user can understand.
    """

    @functools.wraps(method)
    def _call(*args):
        try:
            return {'data': method(*args)}
        except CourierError as e:
            return {'error': {'code': type(e).__name__, 'message': str(e)}}

    return _call


class Bridge:
    """
    What the page can ask for: each public method is a function of
    `window.pywebview.api` there.

    Each call has its own thread, so a long one does not freeze the window. It
    tells how it goes with events. API tokens come in, but never go out.
    """

    def __init__(
        self,
        config_dir: Path,
        storage_dir: Path,
        emit: Callable[[str, Any], None],
        choose_file: Callable[[str, str | None], str | None],
        create_client: Callable[[str, str], KpiClient] = KpiClient,
        create_openrosa_client: Callable[[str, str], OpenRosaClient] = OpenRosaClient,
    ):
        # Without the underscore, pywebview would expose the attributes too
        self._accounts = AccountStore(config_dir)
        # What the user answered to a question, and whether the system remembers it
        self._answer: tuple[str | None, bool] = (None, False)
        self._answered = threading.Event()
        self._choose_file = choose_file
        # `{name of the account: how many times its token was not given}`
        self._closed_token_questions: Counter[str] = Counter()
        self._create_client = create_client
        self._create_openrosa_client = create_openrosa_client
        self._emit = emit
        self._keys = KeyStore(config_dir)
        # `{address of KPI: what all the transfers with this server share}`
        self._limiters: dict[str, RequestLimiter] = {}
        self._lock = threading.Lock()
        self._question_lock = threading.Lock()
        # `{uid of the project that is processed: what stops it}`
        self._running: dict[str, Cancellation] = {}
        self._servers = ServerStore(config_dir)
        self._storage_dir = storage_dir

    @exposed
    def add_account(
        self,
        name: str,
        server: str,
        openrosa_url: str,
        token: str,
        is_token_saved: bool = False,
    ) -> dict:
        """
        `server` is the name of a public one, or the address of KPI.
        """

        if server in PUBLIC_SERVERS:
            server, openrosa_url = PUBLIC_SERVERS[server]
        kpi_url, openrosa_url = normalize_server_url(server), normalize_server_url(
            openrosa_url
        )
        token = token.strip()
        with self._create_client(kpi_url, token) as client:
            username = client.get_username()
        account = self._accounts.add(
            Account(
                name=name.strip(),
                kpi_url=kpi_url,
                openrosa_url=openrosa_url,
                username=username,
            ),
            token,
            is_token_saved,
        )
        self._accounts.use(account.name)
        return self._get_state()

    @exposed
    def add_key(
        self,
        asset_uid: str,
        path: str,
        name: str,
        passphrase: str,
        is_saved: bool,
        must_be_current: bool = False,
    ) -> str:
        """
        Register the private key of a project, and return its name. Without `name`,
        it is the one of the file. `must_be_current` refuses the previous keys of the
        project, once its key changed.
        """

        with self._get_client() as client:
            key, _ = add_project_key(
                client,
                self._keys,
                asset_uid,
                Path(path),
                name or None,
                passphrase or None,
                must_be_current,
            )
        if passphrase:
            self._set_passphrase(key, passphrase, is_saved)
        return key.name

    @exposed
    def answer_question(self, answer: str | None, is_saved: bool) -> None:
        """
        Answer the event `passphrase` or `token`. `None` gives up.
        """

        self._answer = (answer, is_saved)
        self._answered.set()

    @exposed
    def cancel(self, source: str, target_uid: str | None) -> None:
        """
        Stop `pull()` or `push()`, which takes some time: it then returns what was
        done. The arguments are the ones it was called with.
        """

        asset_uid = target_uid if is_export(source) else source
        with self._lock:
            cancellation = self._running.get(asset_uid)
        if cancellation:
            cancellation.request()

    @exposed
    def choose_file(self, kind: str, filename: str | None = None) -> str | None:
        """
        Let the user choose a file, and return its path.

        `kind` is `key`, `new-key`, `xlsform` or `export`. `filename` is the name
        to suggest for a new file.
        """

        return self._choose_file(kind, filename)

    @exposed
    def get_new_key_path(self, name: str) -> str:
        """
        Return where to create a key called `name`, if the user does not choose
        another place.
        """

        return str(self._keys.get_new_path(name.strip()))

    @exposed
    def create_key(self, path: str, name: str, passphrase: str, is_saved: bool) -> str:
        """
        Create a private key with its public key, and return its name.
        """

        key = self._keys.create(Path(path), name, passphrase or None)
        if passphrase:
            self._set_passphrase(key, passphrase, is_saved)
        return key.name

    @exposed
    def encrypt(self, source: str, name: str, key_name: str | None) -> dict:
        """
        Deploy an XLSForm, or a project without submissions, with the public key of
        a registered key. Without `key_name`, the form must already have one.
        """

        account = self._accounts.get()
        with self._get_client(account) as client:
            public_key = self._get_form(client, source)[1]
            if key_name:
                public_key = self._get_key(key_name).public_key
            if not public_key:
                raise CourierError('Choose the key that encrypts the data')
            if is_xlsform(source):
                project = create_encrypted_project(
                    client, Path(source), public_key, account.openrosa_url, name
                )
            else:
                project = encrypt_project(
                    client, source, public_key, account.openrosa_url, name
                )
        self._keys.link(
            public_key, f'{account.kpi_url}/{project["uid"]}', project['name']
        )
        return {'uid': project['uid'], 'name': project['name']}

    @exposed
    def get_keys(self) -> list[dict]:
        return [
            {
                'name': key.name,
                'fingerprint': key.fingerprint,
                'projects': list(key.projects.values()),
                'path': key.path,
                'files': [str(path) for path in self._keys.get_files(key)],
            }
            for key in self._keys.get_all()
        ]

    @exposed
    def get_projects(self) -> list[dict]:
        account = self._accounts.get()
        with self._get_client(account) as client:
            projects = list(client.iterate_projects())
            key_changes = find_key_changes(client, self._keys, projects)
        return [
            {
                'uid': project['uid'],
                'name': project['name'] or UNTITLED,
                'owner': project['owner__username'],
                'status': get_status(project),
                # `None` when the account is not allowed to see all of them
                'submissionsCount': project['deployment__submission_count'],
                'isEncrypted': bool(project['deployment__encrypted']),
                'encryptRefusal': get_encrypt_refusal(project, account.username),
                'pullRefusal': get_pull_refusal(project, account.username),
                'pushRefusal': get_push_refusal(project, account.username),
                'keyAlert': (
                    str(key_changes[project['uid']])
                    if project['uid'] in key_changes
                    else None
                ),
                **self._get_local_state(account, project['uid']),
            }
            for project in projects
        ]

    @exposed
    def get_state(self) -> dict:
        return self._get_state()

    @exposed
    def get_targets(self, account_name: str, asset_uid: str | None) -> list[dict]:
        """
        Return the projects of an account, and why some of them cannot receive
        submissions.

        `asset_uid` is the project of the current account that is sent, if any.
        """

        account = self._accounts.get(account_name)
        sent_url, copy_uids = None, []
        if asset_uid:
            store = self._get_store(self._accounts.get(), asset_uid)
            sent_url = f'{store.server}/{asset_uid}'
            try:
                store.get_project()
            except ProjectNotPulledError:
                # It is downloaded before it is sent, so it has no copy yet
                pass
            else:
                # Older versions of the application did not save what is sent
                store.initialize()
                copy_uids = store.get_copies(account.kpi_url)
        with self._get_client(account) as client:
            projects = list(client.iterate_projects())

        return [
            {
                'uid': project['uid'],
                'name': project['name'] or UNTITLED,
                'refusal': get_push_refusal(
                    project, account.username, is_copy=project['uid'] in copy_uids
                ),
            }
            for project in projects
            # A project cannot receive its own submissions
            if f'{account.kpi_url}/{project["uid"]}' != sent_url
        ]

    @exposed
    def has_supplements(self, asset_uid: str) -> bool:
        """
        Tell whether a project of the current account can have transcripts,
        translations or analysis, i.e. whether any was ever turned on. No submission
        is read, so some may be left out or still empty.
        """

        account = self._accounts.get()
        store = self._get_store(account, asset_uid)
        try:
            if store.get_project().get('courier_advanced_features'):
                return True
        except ProjectNotPulledError:
            pass
        with self._get_client(account) as client:
            return bool(get_advanced_features(client, store))

    @exposed
    def open_folder(self, asset_uid: str) -> None:
        """
        Show what was downloaded in the file manager of the system.
        """

        directory = self._get_store(self._accounts.get(), asset_uid).directory
        if not directory.is_dir():
            raise ProjectNotPulledError('This project is not on this computer yet')
        typer.launch(str(directory))

    @exposed
    def open_log(self, path: str) -> None:
        """
        Open a file that `pull()` or `push()` returned with the application that the
        system uses for it.
        """

        if typer.launch(path):
            raise CourierError(f'{path} cannot be opened')

    @exposed
    def prepare_encryption(self, source: str) -> dict:
        """
        Tell whether a form can be encrypted, without changing anything.
        """

        with self._get_client() as client:
            name, public_key = self._get_form(client, source)
        key = self._keys.find(public_key) if public_key else None
        return {
            'name': name,
            'hasPublicKey': bool(public_key),
            'keyName': key and key.name,
        }

    @exposed
    def prepare_push(
        self, source: str, account_name: str, target_uid: str | None
    ) -> dict:
        """
        Tell what `push()` would do with the same arguments, without sending
        anything.
        """

        account = self._accounts.get(account_name)
        with (
            self._get_client(account) as kpi,
            self._get_openrosa_client(account) as openrosa,
        ):
            if is_export(source):
                destination = Destination(kpi, openrosa, target_uid)
                check_key_change(
                    self._keys,
                    destination.key,
                    destination.name,
                    destination.get_public_key(),
                )
                with open_export(Path(source)) as export:
                    submissions = [*export.submissions, *export.drafts]
                    counts = {
                        'submissionsCount': len(export.submissions),
                        'draftsCount': len(export.drafts),
                        'lostCount': len(export.lost),
                        'otherFormIds': sorted(export.form_ids - {target_uid}),
                    }
                    is_source_encrypted = any(s.is_encrypted for s in submissions)
                    copy_uids = []
            else:
                store = self._get_store(self._accounts.get(), source)
                entries = store.get_entries()
                # Older versions of the application did not save what is sent
                store.initialize()
                destination = target_uid and Destination(kpi, openrosa, target_uid)
                if destination:
                    versions = get_missing_versions(store, destination)
                    check_final_key(
                        store,
                        destination,
                        self._keys,
                        get_final_public_key(store, destination, versions),
                        versions,
                    )
                else:
                    versions = store.get_versions()
                    check_source_key(store, self._keys)
                counts = {
                    'submissionsCount': len(
                        get_pending_entries(
                            store, destination.key if destination else ''
                        )
                    ),
                    'versionsCount': len(versions),
                    'statusesCount': len(
                        get_pending_statuses(
                            store, destination.key if destination else ''
                        )
                    ),
                    'supplementsCount': len(
                        get_pending_supplements(
                            store, destination.key if destination else ''
                        )
                    ),
                }
                is_source_encrypted = any(entry.is_encrypted for entry in entries)
                copy_uids = store.get_copies(account.kpi_url)

            if destination:
                destination.check_can_receive(destination.asset_uid in copy_uids)
                is_encrypted = (
                    bool(destination.get_public_key())
                    if destination.is_deployed
                    else is_source_encrypted
                )
            else:
                # A copy has the same form, with its public key
                is_encrypted = bool(
                    get_settings(store.get_versions()[0]).get('public_key')
                )

            supplements_refusal = None
            if is_export(source):
                # An export of Enketo never has any
                pass
            elif is_encrypted:
                supplements_refusal = ENCRYPTED_REFUSAL
            elif not counts['supplementsCount']:
                supplements_refusal = get_nothing_to_send_reason(store)
            elif destination:
                supplements_refusal = get_supplements_refusal(destination, is_encrypted)
        return {
            'submissionsCount': 0,
            'draftsCount': 0,
            'lostCount': 0,
            'versionsCount': 0,
            'statusesCount': 0,
            'supplementsCount': 0,
            'otherFormIds': [],
            **counts,
            'supplementsRefusal': supplements_refusal,
            'isEncrypted': is_encrypted,
            'losesEncryption': is_source_encrypted and not is_encrypted,
            'copyUids': copy_uids,
        }

    @exposed
    def push(
        self,
        source: str,
        account_name: str,
        target_uid: str | None,
        name: str | None,
        options: dict,
    ) -> dict:
        """
        Send an export of Enketo, or a project of the current account, to
        `target_uid`. Without it, the project is sent to a new one called `name`.
        """

        account = self._accounts.get(account_name)
        push_options = PushOptions(
            can_send_decrypted=bool(options.get('canSendDecrypted')),
            can_send_drafts=bool(options.get('canSendDrafts')),
            can_send_supplements=bool(options.get('canSendSupplements')),
        )
        # The page only knows the source
        on_progress = self._get_progress(source, 'upload')
        threads = self._servers.get_threads(account.kpi_url)
        # An export goes with the project that receives it
        run = self._run(target_uid, account) if is_export(source) else self._run(source)
        with (
            run as (store, cancellation),
            self._get_client(account, cancellation) as kpi,
            self._get_openrosa_client(account, cancellation) as openrosa,
        ):
            kpi.on_pause = openrosa.on_pause = self._get_on_pause(source)
            if is_export(source) or target_uid:
                destination = Destination(kpi, openrosa, target_uid)
            else:
                target_uid = create_copy(store, kpi, name, threads=threads)
                # The user must know about the copy, even if they stop now
                with cancellation.postpone():
                    destination = Destination(kpi, openrosa, target_uid)
            try:
                if is_export(source):
                    with open_export(Path(source)) as export:
                        report = push_export(
                            store,
                            export,
                            destination,
                            self._keys,
                            self._ask_passphrase,
                            push_options,
                            on_progress,
                            threads,
                        )
                else:
                    store.initialize()
                    report = push_project(
                        store,
                        destination,
                        self._keys,
                        self._ask_passphrase,
                        push_options,
                        account.openrosa_url,
                        on_progress,
                        threads,
                    )
            except CancelledError:
                if not cancellation.is_requested:
                    # It is the question about the passphrase
                    raise
                # Nothing was sent yet
                report = PushReport(is_cancelled=True)
            store.initialize()
            log, error_log = write_push_report(
                store, report, destination.name if is_export(source) else None
            )
        return {
            'versionsCount': report.copied_versions,
            'sentCount': report.sent,
            'updatedCount': report.updated,
            'unchangedCount': report.unchanged,
            'failedCount': len(report.failed),
            'deletedCount': report.deleted,
            'draftsCount': report.drafts,
            'statusesCount': report.statuses.sent,
            'transcriptsCount': report.supplements.sent[Kind.TRANSCRIPT],
            'translationsCount': report.supplements.sent[Kind.TRANSLATION],
            'responsesCount': report.supplements.sent[Kind.ANALYSIS],
            'interruption': report.interruption,
            'errors': _get_problems(dict(report.count_errors())),
            'warnings': _get_problems(report.count_warnings()),
            'log': str(log),
            'errorLog': error_log and str(error_log),
            'isCancelled': report.is_cancelled,
            'isComplete': report.is_complete,
            'targetUid': target_uid,
            'targetName': destination.name,
        }

    @exposed
    def register_key(
        self, path: str, name: str, passphrase: str, is_saved: bool
    ) -> str:
        """
        Register a private key that no project uses yet, and return its name.
        Without `name`, it is the one of the file.
        """

        key = self._keys.add(Path(path), name or None, passphrase or None)
        if passphrase:
            self._set_passphrase(key, passphrase, is_saved)
        return key.name

    @exposed
    def pull(self, asset_uid: str) -> dict:
        """
        Download the submissions of a project, decrypt the ones that are encrypted,
        and return what there is on this computer.
        """

        account = self._accounts.get()
        reports = []
        log = None
        problems = Counter()
        results = {
            'createdCount': 0,
            'updatedCount': 0,
            'decryptedCount': 0,
            'newVersionsCount': 0,
            'supplementsCount': 0,
            'missingFormFilesCount': 0,
            'interruption': None,
            'keyAlert': None,
        }
        is_complete = is_cancelled = False
        with self._run(asset_uid, account) as (store, cancellation):
            try:
                with self._get_client(account, cancellation) as client:
                    client.on_pause = self._get_on_pause(asset_uid)
                    report = pull_project(
                        client,
                        store,
                        self._keys,
                        on_progress=self._get_progress(asset_uid, 'download'),
                        threads=self._servers.get_threads(account.kpi_url),
                    )
                reports.append(str(report))
                problems += report.count_problems()
                results |= {
                    'createdCount': report.created,
                    'updatedCount': report.updated,
                    'newVersionsCount': report.new_versions,
                    'supplementsCount': report.supplements,
                    'missingFormFilesCount': len(report.missing_project_files),
                    'interruption': report.interruption,
                    'keyAlert': report.key_change and str(report.key_change),
                }
                is_complete = report.is_complete
                # Not `deployment__encrypted`: a project that is not encrypted anymore
                # may still have encrypted submissions
                if any(
                    entry.is_encrypted and not entry.is_decrypted
                    for entry in store.get_entries()
                ):
                    report = decrypt_project(
                        store,
                        self._keys,
                        self._ask_passphrase,
                        self._get_progress(asset_uid, 'decrypt'),
                        cancellation,
                    )
                    reports.append(str(report))
                    problems += report.count_problems()
                    results['decryptedCount'] = report.decrypted
                    is_complete = is_complete and not report.failed
            except CancelledError:
                if not cancellation.is_requested:
                    # It is the question about the passphrase
                    raise
                is_complete, is_cancelled = False, True
            finally:
                # A single file for both steps, even if the second one failed
                if reports:
                    operation = 'decrypt' if len(reports) > 1 else 'download'
                    log, _ = store.write_report(operation, '\n\n'.join(reports))
        return {
            **results,
            'problems': _get_problems(dict(problems.most_common())),
            'log': log and str(log),
            'isCancelled': is_cancelled,
            'isComplete': is_complete,
            **self._get_local_state(account, asset_uid),
        }

    @exposed
    def remove_account(self, name: str) -> dict:
        self._accounts.remove(name)
        return self._get_state()

    @exposed
    def remove_key(self, name: str, with_files: bool = False) -> None:
        """
        Forget a key, and delete its files if `with_files`.
        """

        self._keys.remove(name, bool(with_files))

    @exposed
    def set_threads(self, kpi_url: str, threads: int) -> dict:
        """
        Change how many requests a server gets at the same time.
        """

        if kpi_url not in {account.kpi_url for account in self._accounts.get_all()}:
            raise CourierError(f'No account uses {kpi_url}')
        if not 1 <= threads <= MAX_THREADS:
            raise CourierError(f'Choose a number between 1 and {MAX_THREADS}')
        self._servers.set_threads(kpi_url, int(threads))
        # The transfers in progress slow down too
        self._get_limiter(kpi_url).set_limit(int(threads))
        return self._get_state()

    @exposed
    def unlink_keys(self, asset_uid: str) -> None:
        """
        Forget that a project of the current account uses the registered keys, once
        its form has a key that the user does not have.
        """

        project_url = f'{self._accounts.get().kpi_url}/{asset_uid}'
        for key in self._keys.get_all():
            if project_url in key.projects:
                self._keys.unlink(key.name, asset_uid)

    @exposed
    def use_account(self, name: str) -> dict:
        self._accounts.use(name)
        return self._get_state()

    def _ask(
        self, question: str, detail: dict, check: Callable[[str], None]
    ) -> tuple[str | None, bool]:
        """
        Ask the page for a secret until `check()` accepts it, or until the user gives
        up. Return it, and whether the system has to remember it.

        `_question_lock` is needed: the page shows one question at a time.
        """

        error = None
        while True:
            self._answered.clear()
            self._emit(question, {**detail, 'error': error})
            self._answered.wait()
            (answer, is_saved), self._answer = self._answer, (None, False)
            if answer is None:
                return None, False
            try:
                check(answer)
            except (AccountError, ApiError, PassphraseError) as e:
                error = str(e)
                continue
            return answer, is_saved

    def _ask_passphrase(self, key: RegisteredKey) -> str:
        pem = Path(key.path).read_bytes()
        with self._question_lock:
            # Another project that needs the same key may have asked in the meantime
            if passphrase := self._keys.get_passphrase(key):
                return passphrase
            passphrase, is_saved = self._ask(
                'passphrase',
                {'key': key.name},
                lambda answer: load_private_key(pem, answer),
            )
            if passphrase is None:
                raise CancelledError('The submissions are still encrypted')
            self._set_passphrase(key, passphrase, is_saved)
            return passphrase

    def _ask_token(self, account: Account) -> str:
        def _check(token: str) -> None:
            with self._create_client(account.kpi_url, token.strip()) as client:
                check_token_owner(account, client.get_username())

        closed_count = self._closed_token_questions[account.name]
        with self._question_lock:
            # The page often needs several things at once from the same account
            try:
                return self._accounts.get_token(account)
            except MissingTokenError:
                pass
            token = None
            if closed_count == self._closed_token_questions[account.name]:
                token, is_saved = self._ask(
                    'token',
                    {
                        'account': account.name,
                        'username': account.username,
                        'host': urlsplit(account.kpi_url).netloc,
                    },
                    _check,
                )
            if token is None:
                self._closed_token_questions[account.name] += 1
                raise CancelledError(f'The API token of {account.name!r} is needed')
            token = token.strip()
            try:
                self._accounts.set_token(account, token, is_saved)
            except AccountError as e:
                self._emit('warning', str(e))
                self._accounts.set_token(account, token, is_saved=False)
            return token

    def _get_client(
        self, account: Account | None = None, cancellation: Cancellation | None = None
    ) -> KpiClient:
        account = account or self._accounts.get()
        token = self._get_token(account)
        client = self._create_client(account.kpi_url, token)
        if cancellation:
            client.cancellation = cancellation
            client.limiter = self._get_limiter(account.kpi_url)
        return client

    def _get_form(self, client: KpiClient, source: str) -> tuple[str, str | None]:
        """
        Return the name of the project that `source` makes, and the public key that
        its form already has.
        """

        if is_xlsform(source):
            settings = get_xlsform_settings(Path(source))
            name = settings.get('form_title') or Path(source).stem
        else:
            asset = client.get_asset(source)
            check_can_be_encrypted(client, asset)
            settings, name = get_settings(asset), asset['name']
        public_key = settings.get('public_key')
        return name, public_key and normalize_public_key(public_key)

    def _get_key(self, name: str) -> RegisteredKey:
        for key in self._keys.get_all():
            if key.name == name:
                return key
        raise KeyStoreError(f'There is no key called {name!r}')

    def _get_limiter(self, kpi_url: str) -> RequestLimiter:
        with self._lock:
            if kpi_url not in self._limiters:
                threads = self._servers.get_threads(kpi_url)
                self._limiters[kpi_url] = RequestLimiter(threads)
            return self._limiters[kpi_url]

    def _get_local_state(self, account: Account, asset_uid: str) -> dict:
        """
        Return what this computer has for a project: its submissions, when they were
        last downloaded, and the names of its private keys.
        """

        project_url = f'{account.kpi_url}/{asset_uid}'
        store = self._get_store(account, asset_uid)
        try:
            entries, pull_date = store.get_entries(), store.get_pull_date()
        except ProjectNotPulledError:
            entries, pull_date = [], None
        return {
            'downloadedCount': len(entries),
            'pullDate': pull_date,
            'stillEncryptedCount': sum(
                entry.is_encrypted and not entry.is_decrypted for entry in entries
            ),
            'keyNames': [
                key.name
                for key in self._keys.get_all()
                if project_url in key.projects and key.has_file
            ],
        }

    def _get_on_pause(self, uid: str) -> Callable[[int], None]:
        """
        Return what tells the page how long a busy server is left alone.
        """

        return lambda seconds: self._emit('pause', {'uid': uid, 'seconds': seconds})

    def _get_openrosa_client(
        self, account: Account, cancellation: Cancellation | None = None
    ) -> OpenRosaClient:
        token = self._get_token(account)
        client = self._create_openrosa_client(account.openrosa_url, token)
        if cancellation:
            client.cancellation = cancellation
            client.limiter = self._get_limiter(account.kpi_url)
        return client

    def _get_progress(self, asset_uid: str, step: str) -> Callable[[int, int], None]:
        emitted_at = 0.0

        def _on_progress(done: int, total: int) -> None:
            nonlocal emitted_at
            now = time.monotonic()
            if done < total and now - emitted_at < PROGRESS_INTERVAL:
                return
            emitted_at = now
            self._emit(
                'progress',
                {'uid': asset_uid, 'step': step, 'done': done, 'total': total},
            )

        return _on_progress

    def _get_state(self) -> dict:
        return {
            'accounts': [
                {
                    'name': account.name,
                    'username': account.username,
                    'kpiUrl': account.kpi_url,
                    'isCurrent': account.is_current,
                    'threads': self._servers.get_threads(account.kpi_url),
                }
                for account in self._accounts.get_all()
            ],
            'servers': {name: urls[0] for name, urls in PUBLIC_SERVERS.items()},
            'maxThreads': MAX_THREADS,
            'storageDir': str(self._storage_dir),
        }

    def _get_store(self, account: Account, asset_uid: str) -> ProjectStore:
        return ProjectStore(self._storage_dir, account.kpi_url, asset_uid)

    def _get_token(self, account: Account) -> str:
        try:
            return self._accounts.get_token(account)
        except MissingTokenError:
            return self._ask_token(account)

    @contextmanager
    def _run(
        self, asset_uid: str, account: Account | None = None
    ) -> Iterator[tuple[ProjectStore, Cancellation]]:
        """
        Give the storage of a project, to a single task at a time, and what
        `cancel()` uses to stop this task.
        """

        cancellation = Cancellation()
        with self._lock:
            if asset_uid in self._running:
                raise CourierError('This project is already being processed')
            self._running[asset_uid] = cancellation
        try:
            store = self._get_store(account or self._accounts.get(), asset_uid)
            yield store, cancellation
        finally:
            with self._lock:
                del self._running[asset_uid]

    def _set_passphrase(
        self, key: RegisteredKey, passphrase: str, is_saved: bool
    ) -> None:
        try:
            self._keys.set_passphrase(key, passphrase, is_saved)
        except KeyStoreError as e:
            # It is kept until the application is closed, like the ones not to save
            self._emit('warning', str(e))


def _get_problems(counts: dict[str, int]) -> list[dict]:
    return [
        {'message': message, 'submissionsCount': count}
        for message, count in counts.items()
    ]
