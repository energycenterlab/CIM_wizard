---
name: test-application
description: >
  Boundary tests for a framework route that calls an advanced-logic
  function. FastAPI TestClient or the test client that folder already
  uses. Use when the user says "system test", "api test", or development
  mode adds a check.
disable-model-invocation: true
---

# Tests (application)

Test the route. The geometry and the parallel merge already have their own tests. This layer checks that the framework calls the function and shapes the HTTP response.

## Where

Next to that app, for example `datalake/` tests, `citydb_gateway/tests/`, or `env_info_modeler/tests/test_<route>.py`. In `citydb_gateway/tests/`, `test_live_*.py` are marked `live` and hit the real database (`pytest -m live`, off by default); a new route test stays offline unless the user asks for a live check. Use the test client already used in that folder. FastAPI means `TestClient`. Do not add Spring Boot, a new test framework, or a live server.

## One path

1. Build the app in the test. Point it at the advanced-logic function.
2. Send one request with a fixture small enough to read.
3. Assert the status code and the response body: ids and the field the route promised.
4. A second test for one bad request the route actually rejects, and the status it returns.

External services stay recorded. Paste the attributes a real call returned into the fixture. The test must not hit a public endpoint.

## Leave out

- A new copy of the core formula inside the test client.
- A database container, unless the user asked for one.
- Tests that write to the live CIM integrated DB without a scenario of their own. Check `cim_wizard_integrated_2026/` routes against a test project-scenario, never an existing user scenario.
