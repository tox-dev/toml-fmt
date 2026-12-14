Quote the entire environment name in `--pin-env` if it contains a quote. Malformed quotes and escapes now produce an
argument error. For example, `"a\q"` used to raise a `KeyError`.
