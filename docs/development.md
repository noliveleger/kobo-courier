# Development

Install the application with its `dev` option, see [Installation](installation.md).

The code style is the one of [KPI](https://github.com/kobotoolbox/kpi).

```shell
pytest
ruff check src tests
black --check src tests
```

Some files of the tests come from ODK Briefcase and Enketo, see
[their origin](../tests/fixtures/README.md).
