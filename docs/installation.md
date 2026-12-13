# Installation

Python 3.12 or later is required. `pip` does not create the virtual environment, so
create it first:

```shell
python3 -m venv .venv
source .venv/bin/activate  # on Windows: .venv\Scripts\activate
pip install -e '.[dev]'
```

If `python3` is an older version, name the one to use, e.g. `python3.12 -m venv .venv`.
Activate the environment again in each new terminal, the `kobo-courier` command is only
available there.
