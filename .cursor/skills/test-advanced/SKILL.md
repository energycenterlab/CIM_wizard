---
name: test-advanced
description: >
  Parity tests for the vectorized and parallel form of a core-logic
  function. Use when the user says "advanced logic", "vectorize",
  "parallel", or "parallelize" together with tests.
disable-model-invocation: true
---

# Tests (advanced logic)

The core-logic function is the oracle. The vectorized function and the parallel run must return that same answer. Do not re-test each branch here; `test-core` already did that.

## Where

`env_info_modeler/tests/test_<module>_parallel.py`. Pytest. Offline. A tiny frame, including one row that sits on a tile edge.

## Two checks

1. Vectorized call on the whole frame equals the core-logic call on the same frame. Same ids, same row count. Geometries equal after the project's metric rounding.
2. Split, run, merge equals one sequential call. Use the split the function declares (`row_batches`, spatial tiles, or spatial blocks). Tiles overlap, so the merged frame must drop the duplicate ids. The edge row is the one that fails when the split is wrong.

A direct call with no worker pool is the sequential side. Start workers only for check 2, and only through the project runner. Expected worker count comes from `config/compute.yaml`, not from a number written in the test.

## Fail

If the answers differ, fix the split or the merge. Do not change the core-logic oracle to match the parallel result.
