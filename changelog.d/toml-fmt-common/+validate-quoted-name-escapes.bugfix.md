Reject malformed quoted names and escape sequences in `name_list_argument` with `ArgumentTypeError` instead of raising
`KeyError`, `IndexError`, or accepting truncated hex escapes and UTF-16 surrogates.
