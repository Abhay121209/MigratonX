# NumPy 2.0.0 release notes (excerpt)

Hand-extracted from the "NumPy 2.0 Python API removals" (NEP 52) and
"Deprecations" sections of https://numpy.org/doc/stable/release/2.0.0-notes.html.
One entry per line so the parser can read it. An entry counts as a simple
rename only when it names exactly one replacement followed by nothing but
"instead".

## Removed from the main namespace (expired deprecations)

- `np.product` was removed. Use `np.prod` instead.
- `np.cumproduct` was removed. Use `np.cumprod` instead.
- `np.sometrue` was removed. Use `np.any` instead.
- `np.alltrue` was removed. Use `np.all` instead.
- `np.round_` was removed. Use `np.round` instead.
- `np.float_` was removed. Use `np.float64` instead.
- `np.complex_` was removed. Use `np.complex128` instead.
- `np.cfloat` was removed. Use `np.complex128` instead.
- `np.longfloat` was removed. Use `np.longdouble` instead.
- `np.singlecomplex` was removed. Use `np.complex64` instead.
- `np.unicode_` was removed. Use `np.str_` instead.
- `np.string_` was removed. Use `np.bytes_` instead.
- `np.NaN` was removed. Use `np.nan` instead.
- `np.NAN` was removed. Use `np.nan` instead.
- `np.Inf` was removed. Use `np.inf` instead.
- `np.Infinity` was removed. Use `np.inf` instead.
- `np.infty` was removed. Use `np.inf` instead.
- `np.PINF` was removed. Use `np.inf` instead.
- `np.NINF` was removed. Use `-np.inf` instead.
- `np.PZERO` was removed. Use `0.0` instead.
- `np.NZERO` was removed. Use `-0.0` instead.
- `np.msort` was removed. Use `np.sort(a, axis=0)` instead.
- `np.asfarray` was removed. Use `np.asarray` with a float dtype instead.
- `np.find_common_type` was removed. Use `np.promote_types` or `np.result_type` instead.
- `np.cast` was removed. Use `np.asarray(arr, dtype=dtype)` instead.
- `np.issubclass_` was removed. Use `issubclass` builtin instead.
- `np.set_string_function` was removed. Use `np.set_printoptions` with a formatter instead.

## Deprecations

- `np.trapz` is deprecated. Use `np.trapezoid` instead.
- `np.in1d` is deprecated. Use `np.isin` instead.
- `np.row_stack` is deprecated. Use `np.vstack` instead.
