# Built-in hage extensions

One folder for each built-in extension: `<id>/extension.json`, and its daemon half, its page
half or both. A built-in imports only `hage.extension_api` (and the standard library and
pydantic); `tests/test_extension_load.py` checks it. A local copy in
`$HAGE_HOME/extensions/<id>/` replaces the whole built-in.
