CONDA_RUN = conda run --no-capture-output -n powergrid

.PHONY: env up down restore setup all test clean

## Create the conda environment from environment.yml
env:
	conda env create -f environment.yml

## Start the PostGIS container and wait until it accepts connections
up:
	docker-compose up -d db
	@echo "Waiting for PostgreSQL to be ready..."
	@until docker-compose exec -T db pg_isready -U powergrid -d National_PowerGrid_ITA > /dev/null 2>&1; do \
		sleep 1; \
	done
	@echo "PostgreSQL is ready."

## Stop and remove the container (data volume preserved)
down:
	docker-compose down

## Restore all pg_custom backups into the running container (idempotent)
restore: up
	$(CONDA_RUN) python scripts/restore_backups.py

## Run idempotent DDL: indexes, synthetic tables, views, length derivation
setup: restore
	$(CONDA_RUN) python scripts/setup_db.py

## Full pipeline: up → restore → setup → voltage/attribute imputation
all: setup
	$(CONDA_RUN) python scripts/impute_attributes.py --all

## Run the test suite
test:
	$(CONDA_RUN) pytest tests/ -v

## Destroy container AND the pg_data volume (WARNING: all DB data is lost)
clean:
	@echo "WARNING: This will delete all database data. Press Ctrl+C to abort."
	@sleep 3
	docker-compose down -v
