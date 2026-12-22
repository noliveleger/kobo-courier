import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich import filesize
from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Column, Table
from typer.core import TyperGroup

from kobo_courier.access import get_pull_refusal, get_push_refusal, get_status
from kobo_courier.accounts import (
    Account,
    AccountStore,
    check_token_owner,
    normalize_server_url,
)
from kobo_courier.api.client import ApiClient
from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.constants import (
    HELP,
    MAX_THREADS,
    NO_UPDATE_HINT,
    PUBLIC_SERVERS,
    TYPER_SETTINGS,
    UID_LENGTH,
)
from kobo_courier.crypto import (
    get_public_key_text,
    load_private_key,
    load_public_key,
    normalize_public_key,
)
from kobo_courier.enketo import EnketoExport, is_export, open_export
from kobo_courier.exceptions import (
    AccountError,
    ApiError,
    AuthenticationError,
    ConfidentialityError,
    CourierError,
    KeyChangedError,
    KeyStoreError,
    MissingTokenError,
    PassphraseError,
    ProjectNotPulledError,
)
from kobo_courier.keys import (
    KeyStore,
    RegisteredKey,
    check_key_name,
    get_fingerprint,
    get_public_key_path,
    suggest_key_name,
)
from kobo_courier.parallel import RequestLimiter
from kobo_courier.paths import (
    get_config_dir,
    get_storage_dir,
)
from kobo_courier.servers import ServerStore
from kobo_courier.services.decrypt import MissingKeyError, decrypt_project
from kobo_courier.services.destination import Destination
from kobo_courier.services.encrypt import (
    check_can_be_encrypted,
    create_encrypted_project,
    encrypt_project,
    get_settings,
)
from kobo_courier.services.keys import (
    KeyChange,
    add_project_key,
    check_key_change,
    find_key_changes,
)
from kobo_courier.services.pull import pull_project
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
from kobo_courier.services.supplements import get_pending_supplements
from kobo_courier.storage import ProjectStore
from kobo_courier.xlsform import get_settings as get_xlsform_settings
from kobo_courier.xlsform import is_xlsform


class _WorkflowGroup(TyperGroup):
    """
    Lists the commands in the order in which they are used.
    """

    ORDER = (
        'accounts',
        'projects',
        'keys',
        'encrypt',
        'decrypt',
        'download',
        'copy',
        'upload',
        'servers',
        'ui',
        'help',
    )

    def list_commands(self, ctx: typer.Context) -> list[str]:
        return sorted(super().list_commands(ctx), key=self.ORDER.index)


app = typer.Typer(
    cls=_WorkflowGroup,
    help=HELP,
    add_completion=False,
    context_settings=TYPER_SETTINGS,
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    rich_markup_mode='rich',
)
accounts_app = typer.Typer(
    help='Add, list or remove the KoboToolbox accounts.',
    context_settings=TYPER_SETTINGS,
    no_args_is_help=True,
)
keys_app = typer.Typer(
    help='Create, add, list or remove the private keys of encrypted projects.',
    context_settings=TYPER_SETTINGS,
    no_args_is_help=True,
)
servers_app = typer.Typer(
    help='Show or change the settings of the servers.',
    context_settings=TYPER_SETTINGS,
    no_args_is_help=True,
)
app.add_typer(accounts_app, name='accounts')
app.add_typer(keys_app, name='keys')
app.add_typer(servers_app, name='servers')

console = Console()
error_console = Console(stderr=True)

AccountOption = Annotated[
    str | None,
    typer.Option('--account', '-a', help='Use it instead of the current account.'),
]
StorageOption = Annotated[
    Path | None,
    typer.Option(help='Folder of the submissions, `./storage` by default.'),
]
DecryptedOption = Annotated[
    bool,
    typer.Option(
        '--decrypted',
        help='Allow encrypted data to go to a project that is not encrypted.',
    ),
]
ProjectArgument = Annotated[
    str, typer.Argument(help='UID of the project, see `kobo-courier projects`.')
]
RefreshOption = Annotated[
    bool, typer.Option('--refresh', help='Download everything again.')
]
ThreadsOption = Annotated[
    int | None,
    typer.Option(
        min=1,
        max=MAX_THREADS,
        help='Maximum simultaneous HTTP connections, instead of the setting of the '
        'server, see `kobo-courier servers`.',
    ),
]
UpdateOption = Annotated[
    bool,
    typer.Option(
        '--update/--no-update',
        help='Download what is new first. With `--no-update`, only what is on this '
        'computer is used, e.g. if the server does not exist anymore.',
    ),
]
YesOption = Annotated[bool, typer.Option('--yes', '-y', help='Do not ask to confirm.')]


@accounts_app.command('add')
def add_account(
    alias: Annotated[
        str,
        typer.Argument(help='What to call this account here, without spaces.'),
    ],
    server: Annotated[
        str, typer.Option(help=f'Public server: {" or ".join(PUBLIC_SERVERS)}.')
    ] = 'global',
    kpi_url: Annotated[
        str | None, typer.Option(help='Address of KPI, for a private server.')
    ] = None,
    openrosa_url: Annotated[
        str | None,
        typer.Option(help='Address of the OpenRosa API, for a private server.'),
    ] = None,
):
    """
    Add an account. Its API token is in the security settings of the account. It can be
    remembered on this computer, otherwise each command asks for it.

    \b
    Examples:
    [cyan]kobo-courier accounts add work --server eu[/cyan]
    [cyan]kobo-courier accounts add mine --kpi-url https://kf.example.org \\
        --openrosa-url https://kc.example.org[/cyan]
    """

    if bool(kpi_url) != bool(openrosa_url):
        raise CourierError('`--kpi-url` and `--openrosa-url` go together')
    if not kpi_url:
        if server not in PUBLIC_SERVERS:
            raise CourierError(f'The server must be {" or ".join(PUBLIC_SERVERS)}')
        kpi_url, openrosa_url = PUBLIC_SERVERS[server]
    kpi_url, openrosa_url = normalize_server_url(kpi_url), normalize_server_url(
        openrosa_url
    )

    # Not an option: it would stay in the history of the shell
    token = typer.prompt('API token', hide_input=True).strip()
    with KpiClient(kpi_url, token) as client:
        username = client.get_username()
    account = AccountStore(get_config_dir()).add(
        Account(
            name=alias, kpi_url=kpi_url, openrosa_url=openrosa_url, username=username
        ),
        token,
        _confirm_saving('API token'),
    )
    console.print(f'Connected to {kpi_url} as [bold]{username}[/bold]')
    if not account.is_current:
        console.print(f'Switch to it with: kobo-courier accounts use {alias}')


@keys_app.command('add')
def add_key(
    path: Annotated[Path, typer.Argument(help='Private key, in PEM format.')],
    project: Annotated[
        str | None,
        typer.Option(help='UID of its project, to check that it is the right key.'),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(
            help='A name of your choice, without spaces. By default, the one of the '
            'file.'
        ),
    ] = None,
    account: AccountOption = None,
):
    """
    Register the private key of a project. Only its location is saved, never its
    content. If it has a passphrase, it can be remembered on this computer.

    Each project can have its own key: the application finds the right one thanks
    to the public key that the form holds.

    \b
    Examples:
    [cyan]kobo-courier keys add path/to/MyPrivateKey.pem \\
        --project aBcDeFgHiJkLmNoPqRsTuV[/cyan]
    [cyan]kobo-courier keys add /Volumes/USB/key.pem --name survey-2026[/cyan]
    """

    if not project:
        key = _register_key(path, name)
        console.print(f'Key [bold]{escape(key.name)}[/bold] added ({key.fingerprint})')
        return

    key_store, path = KeyStore(get_config_dir()), path.expanduser()
    with _get_client(_get_account(account)) as client:
        try:
            key, project_name = add_project_key(client, key_store, project, path, name)
        except PassphraseError:
            passphrase = typer.prompt('Passphrase', hide_input=True)
            key, project_name = add_project_key(
                client, key_store, project, path, name, passphrase
            )
            _offer_to_save_passphrase(key, passphrase)
    console.print(
        f'Key [bold]{escape(key.name)}[/bold] added for the project '
        f'[bold]{escape(project_name)}[/bold] ({key.fingerprint})'
    )


@keys_app.command('create')
def create_key(
    name: Annotated[
        str,
        typer.Argument(
            help='A name of your choice, without spaces, e.g. `survey-2026`.'
        ),
    ],
    path: Annotated[
        Path | None,
        typer.Option(
            help='File of the private key. By default, it goes to the folder of the '
            'application, see `kobo-courier keys list`.'
        ),
    ] = None,
):
    """
    Create a private key with its public key, and register it.

    \b
    Examples:
    [cyan]kobo-courier keys create survey-2026[/cyan]
    [cyan]kobo-courier keys create survey-2026 --path /Volumes/USB/survey.pem[/cyan]
    """

    _create_key(path, name)


@app.command()
def copy(
    project: ProjectArgument,
    to_account: Annotated[
        str | None,
        typer.Option(
            help='Account that receives a copy, see `kobo-courier accounts list`.'
        ),
    ] = None,
    target_asset_uid: Annotated[
        str | None,
        typer.Option(
            help='UID of the project that receives the submissions. By default, a new '
            'project with the same form.',
        ),
    ] = None,
    name: Annotated[str | None, typer.Option(help='Name of the new project.')] = None,
    can_send_decrypted: DecryptedOption = False,
    can_send_supplements: Annotated[
        bool,
        typer.Option(
            '--supplements',
            help='Also copy the transcripts, the translations and the qualitative '
            'analysis to the other project, which is slower. They all become manual.',
        ),
    ] = False,
    is_updated: UpdateOption = True,
    refresh: RefreshOption = False,
    threads: ThreadsOption = None,
    yes: YesOption = False,
    account: AccountOption = None,
    storage: StorageOption = None,
):
    """
    Copy a project to another account or project.

    Choose where with `--to-account`, `--target-asset-uid` or `--name`. The copy on this
    computer is updated first, then what the other project does not have is uploaded to
    it. A project can be copied again to the same one: the submissions that were edited
    since replace the previous ones, unless somebody edited them there too. If the other
    project is encrypted, everything is encrypted here before it is uploaded.

    \b
    Examples:
    [cyan]kobo-courier copy aBcDeFgHiJkLmNoPqRsTuV --to-account work[/cyan]
    [cyan]kobo-courier copy aBcDeFgHiJkLmNoPqRsTuV \\
        --target-asset-uid aXyZeFgHiJkLmNoPqRsTuV[/cyan]
    """

    if name and target_asset_uid:
        raise CourierError('`--name` is for a new project')
    if not (to_account or target_asset_uid or name):
        raise CourierError(
            'Choose where to copy it with `--to-account`, `--target-asset-uid` or '
            '`--name`. To get it on this computer, use '
            f'`kobo-courier download {project}`'
        )
    _check_refresh(refresh, is_updated)

    selected_account = _get_account(account)
    store = _get_store(project, selected_account, storage)
    target_account = (
        AccountStore(get_config_dir()).get(to_account)
        if to_account
        else selected_account
    )
    if is_updated and not _update_local_copy(store, selected_account, threads, refresh):
        error_console.print(NO_UPDATE_HINT)
        raise typer.Exit(1)
    if not (name or target_asset_uid) and target_account == selected_account:
        # Beside the project itself, the same name would look like the same project
        name = f'{store.get_project()["name"]} (copy)'
    options = PushOptions(
        can_send_decrypted=can_send_decrypted,
        can_send_supplements=can_send_supplements,
    )
    _push_project(store, target_asset_uid, name, target_account, options, yes, threads)


@app.command()
def decrypt(
    project: ProjectArgument,
    is_updated: UpdateOption = True,
    refresh: RefreshOption = False,
    threads: ThreadsOption = None,
    account: AccountOption = None,
    storage: StorageOption = None,
):
    """
    Download what is new in an encrypted project, and decrypt it with your keys.

    \b
    Examples:
    [cyan]kobo-courier decrypt aBcDeFgHiJkLmNoPqRsTuV[/cyan]
    [cyan]kobo-courier decrypt aBcDeFgHiJkLmNoPqRsTuV --storage ~/surveys[/cyan]
    """

    _check_refresh(refresh, is_updated)
    selected_account = _get_account(account)
    store = _get_store(project, selected_account, storage)
    is_complete = not is_updated or _update_local_copy(
        store, selected_account, threads, refresh
    )
    if _has_encrypted_submissions(store):
        # What is on this computer is decrypted even if something is missing
        is_complete = _decrypt_submissions(store) and is_complete
    else:
        console.print('Nothing to decrypt: this project has no encrypted submissions')
    if not is_complete:
        raise typer.Exit(1)


@app.command()
def download(
    project: ProjectArgument,
    refresh: RefreshOption = False,
    threads: ThreadsOption = None,
    account: AccountOption = None,
    storage: StorageOption = None,
):
    """
    Download what is new in a project. If it is encrypted, it is decrypted too.

    \b
    Examples:
    [cyan]kobo-courier download aBcDeFgHiJkLmNoPqRsTuV[/cyan]
    [cyan]kobo-courier download aBcDeFgHiJkLmNoPqRsTuV --storage ~/surveys[/cyan]
    """

    selected_account = _get_account(account)
    store = _get_store(project, selected_account, storage)
    is_complete = _download(store, selected_account, threads, refresh)
    if _has_encrypted_submissions(store):
        is_complete = _decrypt_submissions(store) and is_complete
    if not is_complete:
        raise typer.Exit(1)


@app.command()
def encrypt(
    source: Annotated[
        str,
        typer.Argument(
            metavar='xlsform|project',
            help='Path of an XLSForm, or UID of a project without submissions.',
        ),
    ],
    name: Annotated[str | None, typer.Option(help='Name of the project.')] = None,
    key_name: Annotated[
        str | None, typer.Option('--key', help='Name of a registered key.')
    ] = None,
    public_key: Annotated[
        Path | None, typer.Option(help='File of your public key.')
    ] = None,
    private_key: Annotated[
        Path | None, typer.Option(help='File of your private key. It is never sent.')
    ] = None,
    new_key: Annotated[
        Path | None, typer.Option(help='Create the keys, the private one in this file.')
    ] = None,
    yes: Annotated[
        bool, typer.Option('--yes', '-y', help='Do not ask to confirm.')
    ] = False,
    account: AccountOption = None,
):
    """
    Deploy a project whose data is encrypted.

    With an XLSForm, the project is created on the account. The file is not
    changed: the public key is only added to the form of the project. The keys are
    asked for when no option gives them.

    \b
    Examples:
    [cyan]kobo-courier encrypt path/to/MyForm.xlsx[/cyan]
    [cyan]kobo-courier encrypt path/to/MyForm.xlsx \\
        --new-key /Volumes/USB/my-form.pem[/cyan]
    [cyan]kobo-courier encrypt aBcDeFgHiJkLmNoPqRsTuV --public-key public.pem \\
        --private-key private.pem[/cyan]
    """

    if sum(map(bool, (key_name, new_key, public_key or private_key))) > 1:
        raise CourierError(
            'Choose between `--key`, `--new-key`, and `--public-key` with '
            '`--private-key`'
        )

    selected_account = _get_account(account)
    with _get_client(selected_account) as client:
        if is_xlsform(source):
            xlsform_path = Path(source).expanduser()
            settings = get_xlsform_settings(xlsform_path)
            title = name or settings.get('form_title') or xlsform_path.stem
        else:
            xlsform_path = None
            asset = client.get_asset(source)
            check_can_be_encrypted(client, asset)
            settings = get_settings(asset)
            title = name or asset['name'] or source

        form_public_key = settings.get('public_key')
        if form_public_key:
            console.print('This form already has a public key, which is kept')
            if new_key:
                raise CourierError('`--new-key` cannot replace it')
            if key_name and _get_registered_key(
                key_name
            ).public_key != normalize_public_key(form_public_key):
                raise CourierError(f'{key_name!r} is not the key of the form')
            _check_form_keys(form_public_key, public_key, private_key)
        elif key_name:
            form_public_key = _get_registered_key(key_name).public_key
        elif new_key:
            form_public_key = _create_key(new_key).public_key
        elif public_key or private_key:
            form_public_key = _read_keys(public_key, private_key)
        else:
            form_public_key = _ask_keys(title)

        if not yes:
            console.print(
                f'\n[bold]{escape(title)}[/bold] will be deployed on the account '
                f'[bold]{selected_account}[/bold] with the key '
                f'{get_fingerprint(form_public_key)}.\n[yellow]Its data can only be '
                'read with the private key. If that key is lost, nobody can recover '
                'the data, not even KoboToolbox.[/yellow]'
            )
            typer.confirm('Continue?', abort=True)

        with console.status('Deploying the project'):
            project = (
                create_encrypted_project(
                    client,
                    xlsform_path,
                    form_public_key,
                    selected_account.openrosa_url,
                    name,
                )
                if xlsform_path
                else encrypt_project(
                    client, source, form_public_key, selected_account.openrosa_url, name
                )
            )

    console.print(
        f'[green]Encrypted project deployed:[/green] {escape(project["name"])} '
        f'({project["uid"]})'
    )
    if link := (project.get('deployment__links') or {}).get('offline_url'):
        console.print(f'Web form: {link}', soft_wrap=True)
    key_store = KeyStore(get_config_dir())
    key_store.link(
        form_public_key, f'{selected_account.kpi_url}/{project["uid"]}', project['name']
    )
    if not key_store.find(form_public_key):
        _warn(
            'Its private key is not registered. Add it with `kobo-courier keys add` '
            'to decrypt the data'
        )


@app.command('help')
def show_help(
    ctx: typer.Context,
    command: Annotated[
        list[str] | None, typer.Argument(help='e.g. `decrypt` or `accounts add`.')
    ] = None,
):
    """
    Show how to use the application, or one of its commands.
    """

    current_ctx = ctx.parent
    for name in command or []:
        group = current_ctx.command
        subcommand = (
            group.get_command(current_ctx, name)
            if isinstance(group, TyperGroup)
            else None
        )
        if subcommand is None:
            raise CourierError(
                f'There is no command {" ".join(command)!r}. Run `kobo-courier help`'
            )
        current_ctx = subcommand.make_context(
            name, [], parent=current_ctx, resilient_parsing=True
        )
    typer.echo(current_ctx.get_help())


@accounts_app.command('list')
def list_accounts():
    """
    List the accounts. A star shows the current one.
    """

    account_store = AccountStore(get_config_dir())
    accounts = account_store.get_all()
    table = Table(
        '',
        'Alias',
        'Username',
        'KPI',
        'OpenRosa',
        show_lines=True,
    )
    for account in accounts:
        is_current = account.is_current or len(accounts) == 1
        table.add_row(
            '[green]*[/green]' if is_current else '',
            account.name,
            account.username,
            account.kpi_url,
            account.openrosa_url,
        )
    console.print(table)


@keys_app.command('list')
def list_keys():
    """
    List the private keys, with the projects known to use them.
    """

    table = Table(
        # The name is what the other commands expect, it must not be cut
        Column('Name', overflow='fold'),
        'Projects',
        Column('Fingerprint', no_wrap=True, min_width=19),
        Column('Location', overflow='fold'),
        show_lines=True,
    )
    for key in KeyStore(get_config_dir()).get_all():
        table.add_row(
            escape(key.name),
            escape('\n'.join(key.projects.values())),
            key.fingerprint,
            escape(key.path),
        )
    console.print(table)


@servers_app.command('list')
def list_servers():
    """
    List the servers of the accounts, with their settings.
    """

    server_store = ServerStore(get_config_dir())
    accounts = AccountStore(get_config_dir()).get_all()
    table = Table(
        Column('Server', overflow='fold'), 'Accounts', 'Connections', show_lines=True
    )
    for kpi_url in dict.fromkeys(account.kpi_url for account in accounts):
        names = [account.name for account in accounts if account.kpi_url == kpi_url]
        threads = server_store.get_threads(kpi_url)
        table.add_row(kpi_url, ', '.join(names), str(threads))
    console.print(table)


@app.command('ui')
def open_ui(
    storage: StorageOption = None,
    page_url: Annotated[str | None, typer.Option(hidden=True)] = None,
):
    """
    Open the application in a window.

    \b
    Examples:
    [cyan]kobo-courier ui[/cyan]
    [cyan]kobo-courier ui --storage ~/surveys[/cyan]
    """

    from kobo_courier.ui.window import open_window

    open_window((storage or get_storage_dir()).expanduser().resolve(), page_url)


def main():
    try:
        app()
    except CourierError as e:
        error_console.print(f'[red]Error:[/red] {escape(str(e))}', soft_wrap=True)
        if isinstance(e, MissingKeyError):
            error_console.print(
                'Add it with: kobo-courier keys add path/to/MyPrivateKey.pem'
            )
        elif isinstance(e, ConfidentialityError):
            error_console.print('If this is what you want, use `--decrypted`')
        elif isinstance(e, KeyChangedError):
            _print_key_change_hints(e.asset_uid, e.previous_key_names, e.is_encrypted)
        sys.exit(1)


@app.command()
def projects(account: AccountOption = None):
    """
    List the projects, with what your account is allowed to do with each of them.

    \b
    Examples:
    [cyan]kobo-courier projects[/cyan]
    [cyan]kobo-courier projects --account work[/cyan]
    """

    # The UID is meant to be copied, it must not be cut. The rest fits in 80 columns
    table = Table(
        Column('UID', no_wrap=True, min_width=UID_LENGTH),
        'Name',
        Column('Status', width=len('key changed')),
        Column('Allowed', width=len('download')),
        Column('Submissions', min_width=len('Submissions')),
        show_lines=True,
    )
    selected_account = _get_account(account)
    username = selected_account.username
    with _get_client(selected_account) as client:
        projects = list(client.iterate_projects())
        key_changes = find_key_changes(client, KeyStore(get_config_dir()), projects)
        for project in projects:
            owner, name = project['owner__username'], project['name'] or 'Untitled'
            count = project['deployment__submission_count']
            statuses = [get_status(project)]
            if project['deployment__encrypted']:
                statuses.append('encrypted')
            if project['uid'] in key_changes:
                statuses.append('[bold red]key changed[/bold red]')
            commands = []
            if not get_pull_refusal(project, username):
                is_encrypted = project['deployment__encrypted']
                commands += ['decrypt' if is_encrypted else 'download', 'copy']
            if not get_push_refusal(project, username):
                commands.append('upload')
            table.add_row(
                project['uid'],
                escape(name if owner == username else f'{name} (shared by {owner})'),
                ', '.join(statuses),
                '\n'.join(commands),
                # The account may not be allowed to see all the submissions
                '-' if count is None else str(count),
            )
    console.print(table)
    for change in key_changes.values():
        error_console.print()
        _print_key_change(change)


@app.command()
def upload(
    source: Annotated[
        str,
        typer.Argument(
            metavar='zip',
            help='Path of a file exported by Enketo, or of the folder it was '
            'extracted to.',
        ),
    ],
    target_asset_uid: Annotated[
        str | None,
        typer.Option(
            help='UID of the project that receives them. By default, the one that the '
            'file is for.',
        ),
    ] = None,
    can_send_decrypted: DecryptedOption = False,
    can_send_drafts: Annotated[
        bool,
        typer.Option(
            '--drafts',
            help='Also upload the drafts, as they are. They may be incomplete.',
        ),
    ] = False,
    threads: ThreadsOption = None,
    yes: YesOption = False,
    account: AccountOption = None,
    storage: StorageOption = None,
):
    """
    Upload the submissions that Enketo exported to a ZIP file.

    What the project already has is left out, so the same file can be uploaded
    again. If the project is encrypted, everything is encrypted here before it is
    uploaded.

    \b
    Examples:
    [cyan]kobo-courier upload path/to/MyForm_2026-12-12.zip[/cyan]
    [cyan]kobo-courier upload path/to/MyForm_2026-12-12.zip \\
        --target-asset-uid aBcDeFgHiJkLmNoPqRsTuV[/cyan]
    """

    if not is_export(source):
        raise CourierError(
            f'{source} is not a file exported by Enketo. To copy a project, use '
            '`kobo-courier copy`'
        )
    options = PushOptions(
        can_send_decrypted=can_send_decrypted, can_send_drafts=can_send_drafts
    )
    selected_account = _get_account(account)
    with open_export(Path(source).expanduser()) as export:
        _push_export(
            export, target_asset_uid, selected_account, options, yes, storage, threads
        )


@servers_app.command('set')
def set_server(
    server: Annotated[
        str,
        typer.Argument(
            help=f'{" or ".join(PUBLIC_SERVERS)}, or the address of KPI for a private '
            'server.'
        ),
    ],
    threads: Annotated[
        int,
        typer.Option(
            min=1,
            max=MAX_THREADS,
            help='Maximum simultaneous HTTP connections. 4 is a safe choice.',
        ),
    ],
):
    """
    Change the settings of a server. They are shared by all its accounts.

    More connections are faster, but a server that gets too many requests slows down,
    or blocks you for a few minutes. If transfers stop with errors, use fewer.

    \b
    Examples:
    [cyan]kobo-courier servers set eu --threads 8[/cyan]
    [cyan]kobo-courier servers set https://kf.staging.example.org --threads 2[/cyan]
    """

    kpi_url = normalize_server_url(PUBLIC_SERVERS.get(server, (server,))[0])
    if kpi_url not in {a.kpi_url for a in AccountStore(get_config_dir()).get_all()}:
        raise CourierError(
            f'No account uses {kpi_url}, see `kobo-courier servers list`'
        )
    ServerStore(get_config_dir()).set_threads(kpi_url, threads)
    console.print(f'{kpi_url}: {threads} simultaneous HTTP connections at most')


@accounts_app.command('current')
def show_current_account():
    """
    Show the account that the commands use.
    """

    console.print(str(AccountStore(get_config_dir()).get()))


@accounts_app.command('remove')
def remove_account(
    alias: Annotated[str, typer.Argument(help='See `kobo-courier accounts list`.')],
):
    """
    Remove an account. The downloaded submissions are kept.
    """

    AccountStore(get_config_dir()).remove(alias)


@keys_app.command('remove')
def remove_key(
    name: str,
    project: Annotated[
        str | None,
        typer.Option(
            help='UID of a project. Only forget that it uses the key, e.g. once its '
            'form has another key.'
        ),
    ] = None,
):
    """
    Forget a private key, and its passphrase if it was saved. Its file is kept.

    \b
    Examples:
    [cyan]kobo-courier keys remove survey-2026[/cyan]
    [cyan]kobo-courier keys remove survey-2026 --project aBcDeFgHiJkLmNoPqRsTuV[/cyan]
    """

    if project:
        KeyStore(get_config_dir()).unlink(name, project)
        console.print(f'The project {project} does not use {escape(name)} anymore')
    else:
        KeyStore(get_config_dir()).remove(name)


@accounts_app.command('use')
def use_account(
    alias: Annotated[str, typer.Argument(help='See `kobo-courier accounts list`.')],
):
    """
    Switch to another account. `--account` does it for a single command.

    \b
    Examples:
    [cyan]kobo-courier accounts use work[/cyan]
    """

    console.print(f'Current account: {AccountStore(get_config_dir()).use(alias)}')


def _ask_key_name(default: str) -> str:
    """
    Ask for the name of a new key until it is one that can be used.
    """

    names = {key.name for key in KeyStore(get_config_dir()).get_all()}
    while True:
        name = typer.prompt('Name of the key, without spaces', default=default)
        try:
            name = check_key_name(name)
        except KeyStoreError as e:
            _warn(str(e))
            continue
        if name not in names:
            return name
        _warn(f'Another key is already called {name!r}')


def _ask_keys(title: str) -> str:
    """
    Ask which keys to use, and return the public one.
    """

    if not sys.stdin.isatty():
        raise CourierError(
            'Choose the keys with `--key`, `--public-key` or `--new-key`'
        )

    keys = KeyStore(get_config_dir()).get_all()
    console.print('\nWhich keys should encrypt the data?')
    for number, key in enumerate(keys, start=1):
        console.print(f'  {number}. {escape(key.name)} ({key.fingerprint})')
    console.print(f'  {len(keys) + 1}. Other keys that I already have')
    console.print(f'  {len(keys) + 2}. New keys, create them for me')
    choice = 0
    while not 1 <= choice <= len(keys) + 2:
        choice = typer.prompt('Number', type=int)

    if choice <= len(keys):
        return keys[choice - 1].public_key
    if choice == len(keys) + 2:
        name = _ask_key_name(suggest_key_name(title))
        default_path = KeyStore(get_config_dir()).get_new_path(name)
        path = typer.prompt('Where to save the private key', default=str(default_path))
        return _create_key(Path(path).expanduser(), name).public_key

    public_key = typer.prompt('File of the public key')
    private_key = typer.prompt(
        'File of the private key, to decrypt the data (Enter to skip)',
        default='',
        show_default=False,
    )
    return _read_keys(
        Path(public_key).expanduser(),
        Path(private_key).expanduser() if private_key else None,
    )


def _ask_new_passphrase() -> str:
    """
    Ask for an optional passphrase, twice if there is one.
    """

    while True:
        passphrase = typer.prompt(
            'Passphrase to protect it (Enter for none)',
            default='',
            hide_input=True,
            show_default=False,
        )
        if not passphrase or passphrase == typer.prompt(
            'Repeat it', default='', hide_input=True, show_default=False
        ):
            return passphrase
        _warn('The two passphrases are different')


def _ask_passphrase(key: RegisteredKey) -> str:
    """
    Ask for the passphrase until it opens the key, and offer to save it.
    """

    pem = Path(key.path).read_bytes()
    while True:
        passphrase = typer.prompt(f'Passphrase of {key.name}', hide_input=True)
        try:
            load_private_key(pem, passphrase)
        except PassphraseError as e:
            _warn(str(e))
        else:
            _offer_to_save_passphrase(key, passphrase)
            return passphrase


def _ask_token(account: Account) -> str:
    """
    Ask for the API token until the server accepts it, and offer to save it.
    """

    while True:
        token = typer.prompt(f'API token of {account.name}', hide_input=True).strip()
        try:
            with KpiClient(account.kpi_url, token) as client:
                check_token_owner(account, client.get_username())
        except (AccountError, AuthenticationError) as e:
            _warn(str(e))
            continue
        try:
            AccountStore(get_config_dir()).set_token(
                account, token, _confirm_saving('API token')
            )
        except AccountError as e:
            _warn(str(e))
        return token


def _check_form_keys(
    form_public_key: str, public_key: Path | None, private_key: Path | None
) -> None:
    """
    Register the private key of a form that already has a public key.
    """

    if KeyStore(get_config_dir()).find(form_public_key):
        return
    if not (public_key or private_key) and sys.stdin.isatty():
        path = typer.prompt(
            'File of its private key, to decrypt the data (Enter to skip)',
            default='',
            show_default=False,
        )
        private_key = Path(path).expanduser() if path else None
    if public_key or private_key:
        _read_keys(public_key, private_key, normalize_public_key(form_public_key))


def _confirm_saving(secret: str) -> bool:
    return typer.confirm(
        f'Remember the {secret} on this computer, in the password manager of the '
        'system?',
        default=True,
    )


def _check_refresh(refresh: bool, is_updated: bool) -> None:
    if refresh and not is_updated:
        raise CourierError('`--refresh` does not go with `--no-update`')


def _confirm_sending(
    submissions_count: int,
    project_name: str,
    account: Account,
    yes: bool,
    versions_count: int = 0,
    supplements_count: int = 0,
    is_new_project: bool = False,
    statuses_count: int = 0,
) -> None:
    details = [f'{submissions_count} submissions']
    if versions_count:
        details.append(f'{versions_count} versions of the form')
    if statuses_count:
        details.append(f'{statuses_count} validation statuses')
    if supplements_count:
        details.append(
            'the transcripts, translations or analysis of '
            f'{supplements_count} submissions'
        )
    destination = 'new project' if is_new_project else 'project'
    console.print(
        f'\n{", ".join(details)} to upload to the {destination} '
        f'[bold]{escape(project_name)}[/bold], on the account [bold]{account}[/bold]',
        highlight=False,
        soft_wrap=True,
    )
    if not yes and (
        submissions_count or versions_count or supplements_count or statuses_count
    ):
        typer.confirm('Continue?', abort=True)


def _create_key(path: Path | None, name: str | None = None) -> RegisteredKey:
    path = path and path.expanduser()
    passphrase = _ask_new_passphrase() if sys.stdin.isatty() else ''
    key = KeyStore(get_config_dir()).create(path, name, passphrase or None)
    console.print(
        f'Private key: {escape(key.path)}\n'
        f'Public key: {escape(str(get_public_key_path(Path(key.path))))}',
        soft_wrap=True,
    )
    if passphrase:
        _offer_to_save_passphrase(key, passphrase)
    _warn(
        'Keep a copy of the private key in a safe place, away from the submissions'
        + (', and do not lose its passphrase' if passphrase else '')
    )
    return key


def _decrypt_submissions(store: ProjectStore) -> bool:
    """
    Decrypt what is not decrypted yet, and return whether everything could be.
    """

    with _show_progress('Decrypting') as on_progress:
        report = decrypt_project(
            store, KeyStore(get_config_dir()), _ask_passphrase, on_progress
        )
    _print_report(store, 'decrypt', str(report))
    return not report.failed


def _download(
    store: ProjectStore, account: Account, threads: int | None, refresh: bool = False
) -> bool:
    """
    Download what is new in a project, and return whether nothing is missing.
    """

    threads = threads or _get_threads(account)
    with (
        _get_client(account) as client,
        _show_progress('Downloading', client) as on_progress,
    ):
        _limit_requests(threads, client)
        report = pull_project(
            client,
            store,
            KeyStore(get_config_dir()),
            refresh,
            on_progress,
            threads,
        )

    _print_report(store, 'download', str(report))
    if report.key_change:
        error_console.print()
        _print_key_change(report.key_change)
    return report.is_complete


def _get_account(name: str | None) -> Account:
    """
    Return the account to use, after having told the user which one it is.
    """

    account = AccountStore(get_config_dir()).get(name)
    # Not mixed with the result of the command
    error_console.print(f'[dim]Account: {account}[/dim]', highlight=False)
    return account


def _get_client(account: Account) -> KpiClient:
    return KpiClient(account.kpi_url, _get_token(account))


@contextmanager
def _get_clients(account: Account) -> Iterator[tuple[KpiClient, OpenRosaClient]]:
    token = _get_token(account)
    with (
        KpiClient(account.kpi_url, token) as kpi,
        OpenRosaClient(account.openrosa_url, token) as openrosa,
    ):
        yield kpi, openrosa


def _get_registered_key(name: str) -> RegisteredKey:
    for key in KeyStore(get_config_dir()).get_all():
        if key.name == name:
            return key
    raise CourierError(f'There is no key called {name!r}, see `kobo-courier keys list`')


def _get_store(
    asset_uid: str, account: Account, storage_dir: Path | None
) -> ProjectStore:
    return ProjectStore(storage_dir or get_storage_dir(), account.kpi_url, asset_uid)


def _get_threads(account: Account) -> int:
    return ServerStore(get_config_dir()).get_threads(account.kpi_url)


def _get_token(account: Account) -> str:
    try:
        return AccountStore(get_config_dir()).get_token(account)
    except MissingTokenError as e:
        try:
            return _ask_token(account)
        except typer.Abort:
            # Nobody is there to answer, e.g. in a scheduled task
            raise e from None


def _has_encrypted_submissions(store: ProjectStore) -> bool:
    return any(entry.is_encrypted for entry in store.get_entries())


def _limit_requests(threads: int, *clients: ApiClient) -> None:
    limiter = RequestLimiter(threads)
    for client in clients:
        client.limiter = limiter


def _offer_to_save_passphrase(key: RegisteredKey, passphrase: str) -> None:
    is_saved = _confirm_saving('passphrase')
    try:
        KeyStore(get_config_dir()).set_passphrase(key, passphrase, is_saved)
    except KeyStoreError as e:
        _warn(str(e))


def _print_key_change(change: KeyChange) -> None:
    error_console.print(
        f'[bold red]Warning:[/bold red] {escape(str(change))}', soft_wrap=True
    )
    _print_key_change_hints(
        change.asset_uid,
        [key.name for key in change.previous_keys],
        bool(change.public_key),
    )


def _print_key_change_hints(
    asset_uid: str, previous_key_names: list[str], is_encrypted: bool
) -> None:
    lines = []
    if is_encrypted:
        lines += [
            'If you changed it yourself, add the new private key:',
            f'  kobo-courier keys add path/to/NewPrivateKey.pem --project {asset_uid}',
        ]
    lines.append('If the project does not use your keys anymore:')
    lines += [
        f'  kobo-courier keys remove {name} --project {asset_uid}'
        for name in previous_key_names
    ]
    error_console.print(escape('\n'.join(lines)), soft_wrap=True, highlight=False)


def _print_push_hints(report: PushReport) -> None:
    """
    Name the options that send what was left out. The report does not, because the
    window shows it too.
    """

    if report.drafts:
        console.print('To upload the drafts as they are, use `--drafts`')
    if report.supplements.is_disabled:
        console.print(
            'To copy the transcripts, the translations and the analysis, use '
            '`--supplements`',
            soft_wrap=True,
        )


def _print_push_report(
    store: ProjectStore, report: PushReport, name: str | None = None
) -> None:
    path, errors_path = write_push_report(store, report, name)
    _print_text(str(report), path)
    if errors_path:
        console.print(f'Errors: {escape(str(errors_path))}', soft_wrap=True)
    _print_push_hints(report)


def _print_report(store: ProjectStore, operation: str, text: str) -> None:
    path, _ = store.write_report(operation, text)
    _print_text(text, path)


def _print_text(text: str, path: Path) -> None:
    """
    Print a report that was saved in `path`.
    """

    console.print(escape(text), soft_wrap=True)
    console.print(f'\nReport: {escape(str(path))}', soft_wrap=True)


def _read_keys(
    public_key: Path | None,
    private_key: Path | None,
    form_public_key: str | None = None,
) -> str:
    """
    Return the public key of the files, and register the private one if any.

    All the keys that are given must belong together.
    """

    text = form_public_key
    if public_key:
        try:
            content = public_key.expanduser().read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as e:
            raise CourierError(f'{public_key} cannot be read') from e
        text = get_public_key_text(load_public_key(content))
        if form_public_key and text != form_public_key:
            raise CourierError(f'{public_key} is not the public key of the form')
    if private_key:
        text = _register_key(private_key, public_key=text).public_key
    return text


def _register_key(
    path: Path, name: str | None = None, public_key: str | None = None
) -> RegisteredKey:
    """
    Register a private key, which must be the one of `public_key` if given.
    """

    key_store = KeyStore(get_config_dir())
    path = path.expanduser()
    try:
        return key_store.add(path, name, public_key=public_key)
    except PassphraseError:
        passphrase = typer.prompt('Passphrase', hide_input=True)
        key = key_store.add(path, name, passphrase, public_key)
        _offer_to_save_passphrase(key, passphrase)
        return key


def _push_export(
    export: EnketoExport,
    asset_uid: str | None,
    account: Account,
    options: PushOptions,
    yes: bool,
    storage: Path | None,
    threads: int | None,
) -> None:
    if not asset_uid:
        if len(export.form_ids) != 1:
            raise CourierError(
                'This file does not say which project it is for, use '
                '`--target-asset-uid`'
            )
        (asset_uid,) = export.form_ids

    threads = threads or _get_threads(account)
    with _get_clients(account) as (kpi, openrosa):
        _limit_requests(threads, kpi, openrosa)
        destination = Destination(kpi, openrosa, asset_uid)
        destination.check_can_receive()
        key_store = KeyStore(get_config_dir())
        check_key_change(
            key_store, destination.key, destination.name, destination.get_public_key()
        )
        # Next to the submissions of the project, if it was downloaded
        store = _get_store(asset_uid, account, storage)
        submissions_count = len(export.submissions)
        if options.can_send_drafts:
            submissions_count += len(export.drafts)
        _confirm_sending(submissions_count, destination.name, account, yes)
        with _show_progress('Uploading', kpi, openrosa) as on_progress:
            report = push_export(
                store,
                export,
                destination,
                key_store,
                _ask_passphrase,
                options,
                on_progress,
                threads,
            )
    store.initialize()
    _print_push_report(store, report, destination.name)
    if not report.is_complete:
        raise typer.Exit(1)


def _push_project(
    store: ProjectStore,
    asset_uid: str | None,
    name: str | None,
    account: Account,
    options: PushOptions,
    yes: bool,
    threads: int | None,
) -> None:
    threads = threads or _get_threads(account)
    title = name or store.get_project()['name']
    # Older versions of the application did not save what is sent
    store.initialize()
    with _get_clients(account) as (kpi, openrosa):
        _limit_requests(threads, kpi, openrosa)
        key_store = KeyStore(get_config_dir())
        if asset_uid:
            destination = Destination(kpi, openrosa, asset_uid)
            destination.check_can_receive(store.is_copy(destination.key))
            missing_versions = get_missing_versions(store, destination)
            public_key = get_final_public_key(store, destination, missing_versions)
            check_final_key(store, destination, key_store, public_key, missing_versions)
            pending_count = len(get_pending_entries(store, destination.key))
            versions_count = len(missing_versions)
            statuses_count = len(get_pending_statuses(store, destination.key))
            supplements_count = len(get_pending_supplements(store, destination.key))
            title = destination.name
        else:
            check_source_key(store, key_store)
            pending_count = len(get_pending_entries(store, ''))
            versions_count = len(store.get_versions())
            statuses_count = len(get_pending_statuses(store, ''))
            supplements_count = len(get_pending_supplements(store, ''))
            if copy_uids := store.get_copies(account.kpi_url):
                _warn(
                    f'This project was already copied to {", ".join(copy_uids)}. To '
                    'update a copy instead of creating another one, use '
                    '`--target-asset-uid`'
                )
        _confirm_sending(
            pending_count,
            title,
            account,
            yes,
            versions_count,
            supplements_count if options.can_send_supplements else 0,
            not asset_uid,
            statuses_count,
        )

        if not asset_uid:
            with _show_progress('Uploading the files of the form', kpi) as on_progress:
                asset_uid = create_copy(store, kpi, name, on_progress, threads)
            destination = Destination(kpi, openrosa, asset_uid)
            console.print(
                f'Project created: {escape(title)} ({asset_uid})', soft_wrap=True
            )
        with _show_progress('Uploading', kpi, openrosa) as on_progress:
            report = push_project(
                store,
                destination,
                key_store,
                _ask_passphrase,
                options,
                account.openrosa_url,
                on_progress,
                threads,
            )
    _print_push_report(store, report)
    if report.interruption:
        error_console.print(f'To carry on, use `--target-asset-uid {asset_uid}`')
    if not report.is_complete:
        raise typer.Exit(1)


@contextmanager
def _show_progress(
    description: str, *clients: ApiClient
) -> Iterator[Callable[[int, int], None]]:
    """
    Give a function that draws a progress bar from its first call on, so that the
    bar does not get in the way of a question asked before.

    The size of the files that the clients transfer is shown too: a large video may
    take longer than hundreds of submissions. So are the pauses for a busy server.
    """

    progress = Progress(
        TextColumn('{task.description}'),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn('{task.fields[size]}'),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    )
    task = progress.add_task(description, total=None, size='')
    lock = threading.Lock()
    shown_pause = transferred = 0

    def _add_transfer(size: int) -> None:
        nonlocal transferred
        # Files are transferred by several threads
        with lock:
            transferred += size
            progress.update(task, size=filesize.decimal(transferred))

    def _update(done: int, total: int) -> None:
        progress.start()
        progress.update(task, completed=done, total=total)

    def _show_pause(seconds: int) -> None:
        nonlocal shown_pause
        with lock:
            is_new = seconds > shown_pause
            shown_pause = seconds
        pause = f'Server is busy, trying again in {seconds} s'
        progress.update(task, description=pause if seconds else description)
        if is_new and not progress.live.is_started:
            error_console.print(pause)

    for client in clients:
        client.on_pause, client.on_transfer = _show_pause, _add_transfer

    try:
        yield _update
    finally:
        progress.stop()


def _update_local_copy(
    store: ProjectStore, account: Account, threads: int | None, refresh: bool
) -> bool:
    """
    Do as `_download()`, and name the option that goes without it if the server does
    not answer.
    """

    try:
        return _download(store, account, threads, refresh)
    except ApiError:
        try:
            store.get_entries()
        except ProjectNotPulledError:
            pass
        else:
            error_console.print(NO_UPDATE_HINT)
        raise


def _warn(message: str) -> None:
    error_console.print(f'[yellow]Warning:[/yellow] {escape(message)}', soft_wrap=True)
