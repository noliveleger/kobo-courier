import json
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

import keyring
import keyring.errors

from kobo_courier.constants import APP_NAME, TOKEN_VARIABLE
from kobo_courier.exceptions import AccountError, MissingTokenError
from kobo_courier.paths import CONFIG_LOCK, write_config_file


@dataclass(frozen=True)
class Account:
    name: str
    kpi_url: str
    kc_url: str
    username: str
    # The one that is used when no other is chosen
    is_current: bool = False
    # Whether its projects are sent with their transcripts, their translations and
    # their analysis, unless told otherwise
    sends_supplements: bool = False

    def __str__(self) -> str:
        return f'{self.name} ({self.username}, {urlsplit(self.kpi_url).netloc})'


class AccountStore:
    """
    The accounts the user has set up.

    The API tokens go to the keyring of the operating system if the user wants,
    never to the file. Otherwise they are forgotten with this object.
    """

    def __init__(self, config_dir: Path):
        self._path = config_dir / 'accounts.json'
        # The ones that are not in the keyring, `{name of the account: token}`
        self._tokens: dict[str, str] = {}

    def add(self, account: Account, token: str, is_token_saved: bool) -> Account:
        """
        Save an account and return it. The first one becomes the current one.
        """

        if not re.fullmatch(r'[\w.-]+', account.name):
            raise AccountError(
                'An account name can only hold letters, digits, dots, dashes and '
                'underscores'
            )
        self.set_token(account, token, is_token_saved)
        with CONFIG_LOCK:
            accounts = {a.name: a for a in self.get_all()}
            # Adding it again only replaces its token and its addresses
            previous = accounts.get(account.name, account)
            accounts[account.name] = replace(
                account,
                is_current=previous.is_current or not accounts,
                sends_supplements=previous.sends_supplements,
            )
            self._save(list(accounts.values()))
        return accounts[account.name]

    def get(self, name: str | None = None) -> Account:
        """
        Return the account called `name`, or the current one when there is no name.
        """

        accounts = self.get_all()
        if not accounts:
            raise AccountError('No account yet. Run `kobo-courier accounts add` first')
        if name is None:
            for account in accounts:
                # The only one is the current one, whatever the file says
                if account.is_current or len(accounts) == 1:
                    return account
            names = ', '.join(a.name for a in accounts)
            raise AccountError(
                f'Choose an account with `kobo-courier accounts use`: {names}'
            )
        for account in accounts:
            if account.name == name:
                return account
        raise AccountError(f'There is no account called {name!r}')

    def get_all(self) -> list[Account]:
        try:
            accounts = json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        return [Account(**account) for account in accounts]

    def get_token(self, account: Account) -> str:
        variables = [_get_token_variable(account)]
        if len(self.get_all()) == 1:
            variables.append(TOKEN_VARIABLE)
        for variable in variables:
            if token := os.environ.get(variable):
                return token
        if token := self._tokens.get(account.name):
            return token
        try:
            token = keyring.get_password(APP_NAME, account.name)
        except keyring.errors.KeyringError as e:
            raise MissingTokenError(f'The system keyring cannot be read: {e}') from e
        if not token:
            raise MissingTokenError(
                f'The API token of {account.name!r} is not saved. Add the account '
                f'again to save it, or set the {_get_token_variable(account)} '
                'environment variable'
            )
        return token

    def remove(self, name: str) -> None:
        with CONFIG_LOCK:
            account = self.get(name)
            self._tokens.pop(account.name, None)
            _delete_saved_token(account)
            self._save([a for a in self.get_all() if a.name != name])

    def set_supplements(self, name: str, is_enabled: bool) -> Account:
        """
        Choose whether the projects of an account are sent with their transcripts,
        their translations and their analysis, and return the account.
        """

        with CONFIG_LOCK:
            self.get(name)
            self._save(
                [
                    replace(a, sends_supplements=is_enabled) if a.name == name else a
                    for a in self.get_all()
                ]
            )
            return self.get(name)

    def set_token(self, account: Account, token: str, is_saved: bool) -> None:
        """
        Keep the API token of an account, in the keyring if `is_saved`. Otherwise, the
        one that the keyring may have is deleted.
        """

        if not is_saved:
            _delete_saved_token(account)
            self._tokens[account.name] = token
            return
        try:
            keyring.set_password(APP_NAME, account.name, token)
        except keyring.errors.KeyringError as e:
            raise AccountError(
                f'The API token could not be saved in the system keyring ({e}). Go on '
                f'without saving it, or set the {_get_token_variable(account)} '
                'environment variable'
            ) from e
        self._tokens.pop(account.name, None)

    def use(self, name: str) -> Account:
        """
        Make an account the current one, and return it.
        """

        with CONFIG_LOCK:
            self.get(name)
            self._save([replace(a, is_current=a.name == name) for a in self.get_all()])
            return self.get(name)

    def _save(self, accounts: list[Account]) -> None:
        write_config_file(self._path, [asdict(account) for account in accounts])


def check_token_owner(account: Account, username: str) -> None:
    """
    Raise an error if a new API token, which belongs to `username`, is not for this
    account.
    """

    if username != account.username:
        raise AccountError(
            f'This API token belongs to {username!r}, not to {account.username!r}'
        )


def normalize_server_url(url: str) -> str:
    """
    Return the origin of `url`.

    Plain HTTP would expose the API token, so it is only accepted for a server
    that runs on this computer or on a development domain.
    """

    parts = urlsplit(url if '://' in url else f'https://{url}')
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise AccountError(f'{url!r} is not the URL of a server')
    if parts.scheme == 'http' and not _is_local(parts.hostname):
        raise AccountError(f'{url!r} must use HTTPS')
    return f'{parts.scheme}://{parts.netloc}'


def _delete_saved_token(account: Account) -> None:
    try:
        keyring.delete_password(APP_NAME, account.name)
    except keyring.errors.KeyringError:
        # It may have been deleted already, or never saved
        pass


def _get_token_variable(account: Account) -> str:
    suffix = re.sub(r'\W', '_', account.name).upper()
    return f'{TOKEN_VARIABLE}_{suffix}'


def _is_local(hostname: str) -> bool:
    return hostname in ('localhost', '127.0.0.1', '::1') or hostname.endswith(
        ('.localhost', '.local')
    )
