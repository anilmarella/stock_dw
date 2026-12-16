.PHONY: run_pipeline lint lint_fix ui

run_pipeline:
	./automation/run_pipeline.sh

lint:
	uv run sqlfluff lint transformation/models

lint_fix:
	uv run sqlfluff fix transformation/models

# DuckDB UI with the warehouse and sandbox attached read-only. Stops any old UI on its port first.
ui:
	-pkill -f "duckdb.*-ui"
	duckdb -cmd "ATTACH '$(CURDIR)/data/warehouse.duckdb' AS warehouse (READ_ONLY); ATTACH '$(CURDIR)/data/sandbox.duckdb' AS sandbox (READ_ONLY)" -ui
