[← Index](README.md)

# Development

Install the application with its `dev` and `ui` options, see [Installation](installation.md).

The code style is that of [KPI](https://github.com/kobotoolbox/kpi).

```shell
pytest
ruff check src tests
black --check src tests
isort --check src tests
```

To work on the page of the window, run `npm run dev` in `frontend`, then
`kobo-courier ui --page-url http://localhost:5173`. Check it with:

```shell
npm run check
npm run build
```

Some files of the tests come from ODK Briefcase and Enketo, see
[their origin](../tests/fixtures/README.md).

---

← Previous: [Copying a project](copy.md) | [Index](README.md)
