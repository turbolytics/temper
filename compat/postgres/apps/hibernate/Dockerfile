# Runs Hibernate ORM's own test suite against the capture server.
FROM eclipse-temurin:25-jdk
RUN apt-get update && apt-get install -y --no-install-recommends git postgresql-client ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
