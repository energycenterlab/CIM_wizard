---
name: test-core
description: >
  Unit tests for one core-logic function. Pytest, offline, one assertion
  per branch. Use when the user says "unit test" or "core logic" together
  with tests, or when professional design adds a test.
disable-model-invocation: true
---

# Unit tests (core logic)

Test the pure function. Do not test a vectorized rewrite, a worker pool, or a web route.

## Where

`env_info_modeler/tests/test_<module>.py`. Pytest. No database, no network, no live file service.

## Loop

1. Write one failing test for one branch the user has already named.
2. Run that test.
3. Change the function until that test passes.
4. Next branch.

Red-green is the whole method (the same loop as Matt Pocock's `tdd` skill). One behaviour per test.

## What a test is

- A tiny input: a few numbers, or a GeoDataFrame of a handful of rows.
- Call the public function.
- Assert the returned value: the field, the count, or the geometry. Not a private helper.
- Stored coordinates stay EPSG:4326. A length or area assertion uses the EPSG:32632 result the function returns.
- Null in, null out. Do not invent a missing source value so the test can pass.

## Leave out

- A test for a case the function does not handle yet.
- Snapshots of a whole notebook.
- Parametrize grids that hide which branch failed.
