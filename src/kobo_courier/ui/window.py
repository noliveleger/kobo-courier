import json
import os
import sys
from pathlib import Path
from typing import Any

from kobo_courier.exceptions import CourierError
from kobo_courier.keys import KeyStore
from kobo_courier.paths import get_config_dir, make_private_dir
from kobo_courier.ui.bridge import Bridge
from kobo_courier.ui.constants import FILE_TYPES, ICON_PATH, PAGE_PATH, SAVED_FILES


def open_window(storage_dir: Path, page_url: str | None = None) -> None:
    """
    Open the application, and return once it is closed.

    `page_url` is the address of the development server of the page, which is
    the compiled one otherwise.
    """

    try:
        import webview
    except ImportError as e:
        raise CourierError(
            "The window needs another package: pip install 'kobo-courier[ui]'"
        ) from e
    if not page_url and not PAGE_PATH.exists():
        raise CourierError(
            'The page is not compiled: run `npm install` and `npm run build` in '
            '`frontend`'
        )

    def _choose_file(kind: str, filename: str | None) -> str | None:
        if kind == 'new-key':
            directory = make_private_dir(KeyStore(get_config_dir()).directory)
        else:
            directory = SAVED_FILES.get(kind)
        if directory:
            paths = window.create_file_dialog(
                webview.FileDialog.SAVE,
                directory=str(directory if directory.is_dir() else Path.home()),
                save_filename=filename or 'private-key.pem',
            )
        else:
            paths = window.create_file_dialog(
                webview.FileDialog.OPEN,
                file_types=(FILE_TYPES[kind], 'All files (*.*)'),
            )
        # Depending on the system, it is a path or a list of paths
        return paths if isinstance(paths, str) else paths and paths[0]

    def _emit(name: str, detail: Any) -> None:
        # `json.dumps()` escapes everything that is not ASCII, so its result is
        # always a valid piece of JavaScript
        event = f'new CustomEvent("courier:{name}", {{detail: {json.dumps(detail)}}})'
        window.run_js(f'window.dispatchEvent({event})')

    window = webview.create_window(
        'KoboCourier',
        page_url or str(PAGE_PATH),
        js_api=Bridge(get_config_dir(), storage_dir, _emit, _choose_file),
        width=1100,
        height=760,
        min_size=(960, 560),
        text_select=True,
    )
    if sys.platform == 'darwin':
        _leave_dock_on_quit()
    webview.start(debug=bool(page_url), icon=str(ICON_PATH))
    if sys.platform == 'darwin':
        _leave_dock()
    # A download may still be running. It would keep the application alive without
    # its window, and the next one carries on from there
    os._exit(0)


def _leave_dock(*args: Any) -> None:
    """
    Take the application out of the Dock of macOS, which may otherwise keep an empty
    place for it once it is closed.
    """

    import AppKit

    AppKit.NSApplication.sharedApplication().setActivationPolicy_(
        AppKit.NSApplicationActivationPolicyAccessory
    )


def _leave_dock_on_quit() -> None:
    """
    Do it for the menu "Quit" too: it ends the process before `webview.start()`
    returns.
    """

    import AppKit

    AppKit.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
        AppKit.NSApplicationWillTerminateNotification, None, None, _leave_dock
    )
