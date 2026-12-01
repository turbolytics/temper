#!/bin/sh
# Hibernate ORM's own PostgreSQL tests (hibernate-core, the pgsql_ci profile)
# through pgjdbc, at a pinned release. pgjdbc is the version that release
# tests with: 42.7.8 (gradle/libs.versions.toml at 7.4.17).
#
# The suites are the ones that make SQL an application sends: HQL and
# criteria queries, mappings and associations, inheritance, batching,
# locking, identifier generation and sequences, JSON and array types, and
# schema export, update and validation. Left out: caching, bytecode
# enhancement, envers, spatial and vector types (the capture server has
# no PostGIS or pgvector), and the other modules, because they don't change
# the SQL or need other services.
#
# One test fork (test.threads=1), so every test uses hibernate_orm_test_1.
# hibernate_orm_test exists too, as in Hibernate's own PostgreSQL container
# (docker-compose/latest/postgresql.yml), for tests that build their own URL.
set -e
VERSION=7.4.17
psql -q -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE hibernate_orm_test LOGIN SUPERUSER PASSWORD 'hibernate_orm_test'" \
  -c "CREATE DATABASE hibernate_orm_test OWNER hibernate_orm_test" \
  -c "CREATE DATABASE hibernate_orm_test_1 OWNER hibernate_orm_test" >&2
git clone -q --depth 1 -b "$VERSION" https://github.com/hibernate/hibernate-orm /work/hibernate-orm
cd /work/hibernate-orm
# JsonEmbeddableAndSchemaNameTest drops the public schema at teardown and
# doesn't recreate it, so with one shared database every later test fails
# with "no schema has been selected to create in". It's left out.
cat > /tmp/exclude.gradle <<'GRADLE'
allprojects {
  tasks.withType(Test).configureEach {
    filter { excludeTestsMatching 'org.hibernate.orm.test.mapping.embeddable.JsonEmbeddableAndSchemaNameTest' }
  }
}
GRADLE
./gradlew --no-daemon --continue -q -I /tmp/exclude.gradle :hibernate-core:test -Pdb=pgsql_ci -DdbHost="$PGHOST" -Ptest.threads=1 \
  --tests 'org.hibernate.orm.test.query.hql.*' \
  --tests 'org.hibernate.orm.test.query.criteria.*' \
  --tests 'org.hibernate.orm.test.mapping.*' \
  --tests 'org.hibernate.orm.test.inheritance.*' \
  --tests 'org.hibernate.orm.test.batch.*' \
  --tests 'org.hibernate.orm.test.locking.*' \
  --tests 'org.hibernate.orm.test.id.*' \
  --tests 'org.hibernate.orm.test.idgen.*' \
  --tests 'org.hibernate.orm.test.schemaupdate.*' \
  --tests 'org.hibernate.orm.test.schemavalidation.*' \
  > /tmp/gradle.log 2>&1 || true
# The test summary, for the parity notes: Gradle's results, counted.
find hibernate-core/target -name 'TEST-*.xml' -exec grep -ho '<testsuite [^>]*' {} + 2>/dev/null \
  | awk -F'"' '{for(i=1;i<NF;i++){if($i~/ tests=$/)t+=$(i+1); if($i~/ failures=$/)f+=$(i+1); if($i~/ errors=$/)e+=$(i+1); if($i~/ skipped=$/)s+=$(i+1)}} END{print "tests " t+0 ", failures " f+0 ", errors " e+0 ", skipped " s+0}' >&2
# The most common failure messages, so a failure count can be explained.
find hibernate-core/target -name 'TEST-*.xml' -exec grep -ho '<failure message="[^"]\{0,90\}' {} + 2>/dev/null \
  | sed 's/<failure message="//' | sort | uniq -c | sort -rn | head -12 >&2
grep -E "BUILD|What went wrong" /tmp/gradle.log | head -5 >&2
echo "hibernate $VERSION"
