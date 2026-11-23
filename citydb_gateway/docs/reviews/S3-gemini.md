# Gemini review: S3

_Model: gemini-4-argon-high via agy, plan mode, on a snapshot without .env. Generated 2026-11-18T12:14:37+01:00._

1. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L117-L174) (`117-123, 163-174`) - **high** - `lxml_schema()` shares one `@lru_cache`d `etree.XMLSchema` across FastAPI's sync threadpool (`validate.py:34`). `schema.validate(document)` mutates the shared `schema.error_log` (and libxml2's validation context is not thread-safe), so concurrent requests race and overwrite or mix `error_log` entries. - Cache one `etree.XMLSchema` per thread via `threading.local()`, or wrap `schema.validate()` + `list(schema.error_log)` in a `threading.Lock()`.

2. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L184-L212) (`184-195, 202-212`) - **high** - For inputs `> XMLSCHEMA_LAZY_ABOVE_BYTES` (20 MB), `_xmlschema_input()` returns an `xmlschema.XMLResource`, which lacks `.docinfo`. `_has_doctype()` always returns `False`: DOCTYPE declarations without entities are silently accepted, while `<!ENTITY>` triggers `PyDefusedXmlException` / `XMLResourceError` (not a subclass of `XMLResourceParseError`), escaping line 211 as an unhandled 500. Also `allow="local"` permits local URI access on untrusted input. - Pass `allow="none"` (with a stream), catch `xmlschema.XMLResourceError`, and reject `<!DOCTYPE` before/during lazy iteration.

3. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L71-L144) (`71-79, 99-105, 126-144`) - **medium** - `local_path_for_url()` does not normalize `..` segments, so `http://schemas.opengis.net/../../...` traverses outside `root`. In `_BundleResolver.resolve()`, returning `None` for non-`http(s)` URLs (`file://` or relative paths) falls back to libxml2's default local-file resolver; `_xmlschema_uri_mapper()` similarly passes unmapped URLs through under `allow="local"`. - Resolve `(root / host_and_path).resolve()` and verify `.is_relative_to(root.resolve())`; reject all non-bundle URLs in both resolvers.

4. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L113-L161) (`113-114, 151-161, 188-189`) - **medium** - `document.docinfo.doctype` is checked only *after* `etree.parse()`. In libxml2, `resolve_entities=False` still expands parameter entities (`%pe;`) in the internal DTD subset and general entities inside attribute values during `etree.parse()`. - Reject `<!DOCTYPE` in the XML prolog before full DOM parsing (or via a SAX/streaming check).

5. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L132-L144) (`132-144`) - **medium** - `validation="lax"` records schema compilation errors in `schema.all_errors` and leaves broken components unvalidated or degraded to `anyType`, silently masking broken bundle imports or future XSD regressions. - Assert after building `XMLSchema10` that `schema.all_errors` contains only the known `referenceSystems.xsd` restriction error(s) and `not schema.maps.not_built`.

6. [app/routers/validate.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/routers/validate.py#L18-L30) (`18-30`) - **medium** - `spool_upload()` only unlinks the `delete=False` temp file when `written > max_bytes`. If `upload.file.read()` or `handle.write()` raises (disconnect or `ENOSPC`), the temp file leaks. - Unlink `Path(handle.name)` inside `except BaseException:` before re-raising.

7. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L147-L154) (`147-154`) - **medium** - `lxml` parses the full file into memory up to `UPLOAD_MAX_BYTES` (200 MB), using ~1–2 GB RAM per request, and fails with `huge text node` on `<gml:posList>` > 10 MB (`huge_tree=False`). - Reject or switch `lxml` requests above `XMLSCHEMA_LAZY_ABOVE_BYTES` to `xmlschema` lazy mode.

8. [app/validation/xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/app/validation/xsd.py#L171-L212) (`171, 209-212`) - **low** - `validate_with_xmlschema` drops `error.position` on `XMLSyntaxError`; reports parent `error.sourceline`/`error.path` instead of `error.elem[error.index]` on child errors; and `lxml` sets `column=0` when unknown. - Extract `error.position`, inspect `error.elem[error.index]` when `error.index is not None`, and use `entry.column or None`.

9. [scripts/build_schema_bundle.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/scripts/build_schema_bundle.py#L53-L61) (`53-61`) - **low** - `shutil.rmtree(BUNDLE_DIR)` runs before checking `SOURCE_DIR` exists, deleting the bundle if sources are missing. - Verify all source files exist (or stage into a temp directory) before replacing `BUNDLE_DIR`.

10. [tests/test_validation_xsd.py](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S3/citydb_gateway/tests/test_validation_xsd.py#L1-L73) (`1-73`) - **medium** - Missing tests for `/validate/citygml` and 413 cleanup, `> XMLSCHEMA_LAZY_ABOVE_BYTES` lazy path (including DOCTYPE/XXE), `max_errors` truncation, malformed XML in `xmlschema`, `..` URL traversal, and concurrent `lxml` validation. - Add tests covering each case.

Verdict: fix first

---

## Claude triage

| # | Decision | Reason / change |
|---|---|---|
| 1 | Accepted | One compiled lxml `XMLSchema` per thread (`threading.local`), because `error_log` lives on the instance. |
| 2 | Accepted | A DOCTYPE is now refused by a prolog sniff **before** either engine parses. The lazy path opens a stream with `allow="none"`, and `XMLResourceError` and `ElementTree.ParseError` are caught. Found while fixing: `xmlschema.XMLResourceParseError` does not exist in xmlschema 4, so the old `except` would itself have raised. Test: `test_doctype_is_refused_on_the_streaming_path`. |
| 3 | Accepted | `local_path_for_url` resolves the path and requires it to stay under the bundle. The lxml resolver now refuses every non-bundle URL or file instead of falling back to libxml2. Test: `test_dot_dot_url_cannot_leave_the_bundle`. |
| 4 | Accepted | Covered by the pre-parse DOCTYPE sniff in 2. |
| 5 | Accepted | After the lax build, the code requires `schema.built` and allows schema errors only from `referenceSystems.xsd`; anything else raises. Measured: `all_errors` is empty today. |
| 6 | Accepted | `spool_upload` unlinks the temp file on any exception. Test: `test_oversized_upload_gets_413_and_leaves_no_temp_file`. |
| 7 | Accepted | lxml requests above 20 MB go to the streaming xmlschema engine, and the report names the engine that ran. Test: `test_large_documents_are_routed_to_streaming_xmlschema`. |
| 8 | Accepted, partly | Column 0 now becomes null, and XML syntax errors on the xmlschema path keep their position. Not done: reporting the child element; the parent path plus the reason already names it. |
| 9 | Accepted | The build script checks every source exists before replacing the bundle. |
| 10 | Accepted, partly | Tests added for 2, 3, 6 and 7, for truncation, and for malformed XML under xmlschema. No concurrency stress test. |
