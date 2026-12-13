# Apache Spark's Thrift Server with Delta Lake, the setup dbt-spark's own tests use
# (method: thrift). Delta makes merge, update and delete work, so the incremental
# and snapshot checks test dbt-spark, not a table format without them.
#
# Spark 3.5.3 is the release Delta 3.3.2 was built against (its build.sbt): on Spark 3.5.10,
# Delta's CREATE OR REPLACE TABLE fails with "does not support truncate in batch mode".
#
# The Delta jars are baked in, checked by SHA-256 (their SHA-1s match Maven
# Central's), because a cell's network has no route out: nothing downloads at start.
FROM apache/spark:3.5.3-java17@sha256:a1f2c9dcecb36c0f5c342be340b368883cfaa1d7ab23e6e222c8a93157b73a74
USER root
ADD --checksum=sha256:4e92085d5d794cf949c50bb665b91384857cad58680c2d0bfc9c7ad353e98e85 \
    https://repo1.maven.org/maven2/io/delta/delta-spark_2.12/3.3.2/delta-spark_2.12-3.3.2.jar /opt/spark/jars/
ADD --checksum=sha256:c096975a2ca97ccc9b4005aa5cce16c9ac3903139d340da6665b66ace67d7c36 \
    https://repo1.maven.org/maven2/io/delta/delta-storage/3.3.2/delta-storage-3.3.2.jar /opt/spark/jars/
COPY spark-defaults.conf /opt/spark/conf/spark-defaults.conf
RUN chmod 644 /opt/spark/jars/delta-*.jar /opt/spark/conf/spark-defaults.conf
USER spark
ENV SPARK_NO_DAEMONIZE=true
WORKDIR /tmp
EXPOSE 10000
ENTRYPOINT ["/opt/spark/sbin/start-thriftserver.sh"]
