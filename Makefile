# Temper proves itself with Temper. `make check-matrix` is what CI runs.

TEMPER  := go run ./cmd/temper
EXAMPLE := examples/inventory

# The website lives in temper-platform. Publishing writes report snapshots into
# its site/, and the findings tools run its site builder against this checkout.
PLATFORM ?= ../temper-platform

.PHONY: test evidence matrix check-matrix example example-matrix compat-postgres check-compat-postgres isolate-compat-postgres confirm-compat-postgres inherit-compat-postgres pdf-compat-report publish-compat-report correctness-clickhouse check-correctness-clickhouse journeys-dbt publish-journeys-report private-journeys-report check-journeys-dbt refresh-projects findings-check

test:
	go vet ./...
	go test ./...

# Fresh evidence for every level of this repository.
evidence:
	$(TEMPER) clean
	$(TEMPER) run --level unit -- go test ./...
	$(TEMPER) run --level integration -- go test -tags integration -run '^TestIntegration' ./...

# Regenerate temper/status and MATRIX.md from fresh evidence.
matrix: evidence
	$(TEMPER) matrix --all-levels

# Fail if the committed statuses or MATRIX.md disagree with fresh evidence.
check-matrix: evidence
	$(TEMPER) matrix --check --all-levels

# The example, end to end: fresh evidence, then a check of its committed matrix.
example:
	$(TEMPER) --root $(EXAMPLE) clean
	$(TEMPER) --root $(EXAMPLE) run --level unit -- go -C $(EXAMPLE) test ./...
	$(TEMPER) --root $(EXAMPLE) run --level integration -- go -C $(EXAMPLE) test -tags integration -run '^TestIntegration' ./...
	$(TEMPER) --root $(EXAMPLE) matrix --check --all-levels

# Regenerate the example's committed matrix.
example-matrix:
	$(TEMPER) --root $(EXAMPLE) clean
	$(TEMPER) --root $(EXAMPLE) run --level unit -- go -C $(EXAMPLE) test ./...
	$(TEMPER) --root $(EXAMPLE) run --level integration -- go -C $(EXAMPLE) test -tags integration -run '^TestIntegration' ./...
	$(TEMPER) --root $(EXAMPLE) matrix --all-levels

# The Postgres compatibility matrix. compat/postgres holds the method only;
# its results go to a checkout of the private results repository:
#   make compat-postgres RESULTS=../temper-platform/results
COMPAT        := compat/postgres
COMPAT_SUBJECTS := postgres.reference pg_duckdb.release doltgres.release yugabyte.release pg_clickhouse.release
# Pass 2 and the confirmation rounds run on STACKS server stacks at once.
# Pass 2 runs RUNS times and the runs must agree; each stack's servers are
# recreated every RECYCLE checks. Every stage refuses to start below
# DISK_MIN_GB of free Docker disk. The ledger records TEMPER_COMMIT.
STACKS      ?= 1
RUNS        ?= 2
RECYCLE     ?= 500
DISK_MIN_GB ?= 20
ROUNDS      ?= 10
TEMPER_COMMIT ?= $(shell git rev-parse HEAD 2>/dev/null)
export STACKS RUNS RECYCLE DISK_MIN_GB ROUNDS TEMPER_COMMIT

compat-postgres:
	@test -n "$(RESULTS)" || { echo "set RESULTS to a checkout of the private results repository"; exit 2; }
	$(TEMPER) --root $(COMPAT) clean --out $(abspath $(RESULTS))/postgres
	mkdir -p $(abspath $(RESULTS))/postgres/ledger
	for s in $(COMPAT_SUBJECTS); do \
		COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger $(TEMPER) --root $(COMPAT) run --out $(abspath $(RESULTS))/postgres --level compat -- \
			$(TEMPER) --root $(COMPAT) scenarios run --scenario compat.replay --subject $$s --build || true; \
	done
	$(TEMPER) --root $(COMPAT) matrix --all-levels --out $(abspath $(RESULTS))/postgres || test $$? -eq 1
	for s in $(COMPAT_SUBJECTS); do \
		COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger docker compose -f $(COMPAT)/compose.yml run --rm -v $(abspath $(RESULTS))/postgres:/results oracle report $$s /results/reports/$$s; \
	done

# Rerun pass 2 alone on a ledger whose pass 1 already ran, then the report.
#   make isolate-compat-postgres SUBJECT=yugabyte.release RESULTS=../temper-platform/results STACKS=2
isolate-compat-postgres:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger sh $(COMPAT)/recipe/isolate.sh $(SUBJECT)
	COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger docker compose -f $(COMPAT)/compose.yml run --rm --no-deps -v $(abspath $(RESULTS))/postgres:/results oracle report $(SUBJECT) /results/reports/$(SUBJECT)

# Confirm every bucket: ROUNDS rounds, up to STACKS at once, each on freshly
# created servers, then confirm.json beside report.json. Run make
# compat-postgres first.
#   make confirm-compat-postgres SUBJECT=pg_duckdb.release RESULTS=../temper-platform/results STACKS=2
confirm-compat-postgres:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	RESULTS=$(abspath $(RESULTS)) sh $(COMPAT)/recipe/confirm.sh $(SUBJECT)

# Which of a product's issue groups it inherits from its base PostgreSQL
# release: each group's statement, alone, on the stock release. Writes
# inherit.json beside buckets.json. Run make compat-postgres first.
#   make inherit-compat-postgres SUBJECT=yugabyte.release RESULTS=../temper-platform/results
INHERIT := COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger docker compose -p compat-inherit -f $(COMPAT)/compose.yml
inherit-compat-postgres:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	$(INHERIT) build oracle
	set -e; svc=$$($(INHERIT) run --rm --no-deps -T oracle subjects --base-services $(SUBJECT) | tail -1); \
	$(INHERIT) up -d --wait --force-recreate --renew-anon-volumes $$svc; \
	status=0; $(INHERIT) run --rm --no-deps -v $(abspath $(RESULTS))/postgres:/results oracle inherit $(SUBJECT) /results/reports/$(SUBJECT) || status=$$?; \
	$(INHERIT) down --volumes; exit $$status

# One product's report PDFs, for the vendor: oracle page --private, then the
# renderer. Everything lands in the results checkout, under
# RESULTS/postgres/reports/SUBJECT/private/ (page.json, findings.csv,
# buckets.json, teaser.pdf, report.pdf). Nothing is written into temper.
#   make pdf-compat-report SUBJECT=yugabyte.release RESULTS=../temper-platform/results
pdf-compat-report:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	docker compose -f $(COMPAT)/compose.yml run --rm --no-deps -T -v $(abspath $(RESULTS))/postgres:/results \
		oracle page $(SUBJECT) /results/reports/$(SUBJECT) /results/reports/$(SUBJECT)/private --private
	docker compose -f $(COMPAT)/compose.yml --profile pdf run --rm -T -v $(abspath $(RESULTS))/postgres:/results \
		pdf python -m pdf /results/reports/$(SUBJECT)/private

# Publish one product's report: its review.yml must say status: published.
# Withheld findings stay out of every file. The snapshot goes to
# PLATFORM/site/reports/; commit it in a temper-platform PR.
#   make publish-compat-report SUBJECT=pg_duckdb.release RESULTS=../temper-platform/results
publish-compat-report:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	@test -d $(PLATFORM)/site || { echo "set PLATFORM to a temper-platform checkout"; exit 2; }
	mkdir -p $(PLATFORM)/site/reports/postgres-17
	docker compose -f $(COMPAT)/compose.yml run --rm --no-deps -v $(abspath $(RESULTS))/postgres:/results:ro \
		-v $(abspath $(PLATFORM))/site/reports:/site-reports oracle page $(SUBJECT) /results/reports/$(SUBJECT) /site-reports/postgres-17/$(SUBJECT)

# Without RESULTS, only the declarations are checked (CI has no results).
check-compat-postgres:
	$(TEMPER) --root $(COMPAT) check
	@if [ -n "$(RESULTS)" ]; then $(TEMPER) --root $(COMPAT) matrix --check --all-levels --out $(abspath $(RESULTS))/postgres; fi

# The ClickHouse correctness audit. correctness/clickhouse holds the method
# only; its results go to a checkout of the private results repository:
#   make correctness-clickhouse RESULTS=../temper-platform/results
CH          := correctness/clickhouse
CH_VERSIONS := v26_11 v26_8 v26_3
CH_LEVELS   := conformance concurrency faults

correctness-clickhouse:
	@test -n "$(RESULTS)" || { echo "set RESULTS to a checkout of the private results repository"; exit 2; }
	$(TEMPER) --root $(CH) clean --out $(abspath $(RESULTS))/clickhouse
	for v in $(CH_VERSIONS); do for shape in single replicated; do for level in $(CH_LEVELS); do \
		$(TEMPER) --root $(CH) run --out $(abspath $(RESULTS))/clickhouse --level $$level -- \
			$(TEMPER) --root $(CH) scenarios run --scenario $$shape.$$level --subject clickhouse.$$v.$$shape --build || true; \
	done; done; done
	for v in $(CH_VERSIONS); do for level in $(CH_LEVELS); do \
		$(TEMPER) --root $(CH) run --out $(abspath $(RESULTS))/clickhouse --level $$level -- \
			$(TEMPER) --root $(CH) scenarios run --scenario quorum.$$level --subject clickhouse.$$v.replicated || true; \
	done; done
	for v in $(CH_VERSIONS); do for shape in single replicated; do for level in conformance concurrency; do \
		$(TEMPER) --root $(CH) run --out $(abspath $(RESULTS))/clickhouse --level $$level -- \
			$(TEMPER) --root $(CH) scenarios run --scenario delete.$$shape.$$level --subject clickhouse.$$v.$$shape || true; \
	done; done; done
	$(TEMPER) --root $(CH) matrix --all-levels --out $(abspath $(RESULTS))/clickhouse || test $$? -eq 1

# Without RESULTS, only the declarations are checked (CI has no results).
check-correctness-clickhouse:
	$(TEMPER) --root $(CH) check
	@if [ -n "$(RESULTS)" ]; then $(TEMPER) --root $(CH) matrix --check --all-levels --out $(abspath $(RESULTS))/clickhouse || test $$? -eq 1; fi

# dbt onboarding journeys. journeys/dbt holds the method only; its results (the
# per-run ledger and the generated page.json) go to the private results repo,
# one directory per report: RESULTS/dbt/<report>/.
#   make journeys-dbt REPORT=dbt-postgres RESULTS=../temper-platform/results
# Every cell the report's manifest names runs in the pinned runner container,
# K times on fresh state (fewer for credentialed subjects); a failed cell fails
# the target.
JOURNEYS := journeys/dbt
REPORT   ?= dbt-postgres
journeys-dbt:
	@test -n "$(RESULTS)" || { echo "set RESULTS to a checkout of the private results repository"; exit 2; }
	sh $(JOURNEYS)/recipe/run.sh $(REPORT) $(abspath $(RESULTS))/dbt/$(REPORT)

# Publish one journeys report: oracle page reads the private ledger + review.yml
# and writes the page under PLATFORM/site/journeys/<report>/. Commit the
# snapshot in a temper-platform PR.
#   make publish-journeys-report REPORT=dbt-postgres RESULTS=../temper-platform/results
publish-journeys-report:
	@test -n "$(RESULTS)" || { echo "set RESULTS to a checkout of the private results repository"; exit 2; }
	@test -d $(PLATFORM)/site || { echo "set PLATFORM to a temper-platform checkout"; exit 2; }
	mkdir -p $(PLATFORM)/site/journeys
	docker compose -f $(JOURNEYS)/compose.yml run --rm --no-deps \
		-v $(abspath $(RESULTS))/dbt/$(REPORT):/results:ro -v $(abspath $(PLATFORM))/site/journeys:/site-journeys \
		oracle page --report $(REPORT) --root /journeys --results /results --out /site-journeys/$(REPORT)

# Render a journeys report that is sent, not published (e.g. one with hosted
# results): page.json and the built site stay in OUT, never under the platform's
# site/, and the report becomes one self-contained HTML file, OUT/<report>.html.
# The page is built with the platform's site builder.
#   make private-journeys-report REPORT=<id> RESULTS=<dir with ledger/> OUT=<private dir>
private-journeys-report:
	@test -n "$(RESULTS)" -a -n "$(OUT)" || { echo "set REPORT, RESULTS (the dir holding ledger/ and review.yml) and OUT (a private dir)"; exit 2; }
	mkdir -p $(abspath $(OUT))/journeys
	docker compose -f $(JOURNEYS)/compose.yml run --rm --no-deps -v $(abspath $(RESULTS)):/results:ro \
		-v $(abspath $(OUT))/journeys:/out oracle page --report $(REPORT) --root /journeys --results /results --out /out/$(REPORT)
	@test -d $(PLATFORM)/site || { echo "set PLATFORM to a temper-platform checkout"; exit 2; }
	go -C $(PLATFORM) run ./site -temper $(CURDIR) -out $(abspath $(OUT))/site -no-analytics -journeys $(abspath $(OUT))/journeys
	docker compose -f $(JOURNEYS)/compose.yml run --rm --no-deps -v $(abspath $(OUT)):/o oracle standalone \
		--page /o/site/journeys/$(REPORT)/index.html --css /o/site/style.css --out /o/$(REPORT).html

check-journeys-dbt:
	cd $(JOURNEYS)/recipe/oracle && ./oracle pytest -q

# Update the GitHub stars in findings/projects.csv. Set GITHUB_TOKEN to raise
# the API's rate limit. Commit the result.
refresh-projects:
	go -C $(PLATFORM) run ./site -temper $(CURDIR) -refresh-projects

# Check every finding's GitHub issue, PR or Discussion against
# findings/snapshot.json. The GraphQL API that serves Discussions needs a token.
findings-check:
	GITHUB_TOKEN=$${GITHUB_TOKEN:-$$(gh auth token 2>/dev/null)} go -C $(PLATFORM) run ./site -temper $(CURDIR) -check-findings
