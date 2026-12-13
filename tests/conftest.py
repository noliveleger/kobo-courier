import gc
import threading

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class MemoryKeyring(KeyringBackend):
    """
    Keeps the tests away from the keyring of the developer.
    """

    priority = 1

    def __init__(self):
        super().__init__()
        self._passwords = {}

    def delete_password(self, service, username):
        if self._passwords.pop((service, username), None) is None:
            raise PasswordDeleteError('Password not found')

    def get_password(self, service, username):
        return self._passwords.get((service, username))

    def set_password(self, service, username, password):
        self._passwords[service, username] = password


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.setenv('KOBO_COURIER_CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.setenv('KOBO_COURIER_STORAGE_DIR', str(tmp_path / 'storage'))
    monkeypatch.delenv('KOBO_COURIER_TOKEN', raising=False)
    previous_keyring = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(previous_keyring)


@pytest.fixture(autouse=True)
def no_thread_left():
    """
    Python would end these threads much later, maybe while another one is needed.
    """

    gc.disable()
    yield
    threads = [t.name for t in threading.enumerate() if 'ThreadPool' in t.name]
    gc.enable()
    assert threads == []


@pytest.fixture(autouse=True)
def short_pauses(monkeypatch):
    """
    Do not wait for a busy server as long as a real one needs.
    """

    monkeypatch.setattr('kobo_courier.parallel.FIRST_PAUSE', 0.01)
