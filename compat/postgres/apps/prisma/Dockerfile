# Runs Prisma's own test suites against the capture server.
FROM node:22-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git postgresql-client ca-certificates \
 && rm -rf /var/lib/apt/lists/* && corepack enable
WORKDIR /work
