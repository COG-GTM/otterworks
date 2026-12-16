FROM sbtscala/scala-sbt:eclipse-temurin-jammy-17.0.10_7_1.9.9_3.4.1 AS builder

WORKDIR /app
COPY build.sbt ./
COPY project/ ./project/
RUN sbt update || true

COPY src ./src
RUN sbt assembly

FROM eclipse-temurin:25-jre-jammy
# JSSE in JDK 25 offers the X25519MLKEM768 (ML-KEM hybrid) group. Prefer it for
# every outbound TLS connection, with secp384r1 as the classical fallback and
# secp256r1 last for servers that offer nothing else (Postgres' default
# ssl_ecdh_curve is prime256v1). JDK_JAVA_OPTIONS also reaches `java` commands
# that override the ENTRYPOINT (e.g. Helm CronJobs).
ENV JDK_JAVA_OPTIONS="-Djdk.tls.namedGroups=X25519MLKEM768,secp384r1,secp256r1"
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app/target/scala-3.4.0/analytics-service-assembly-*.jar app.jar

RUN useradd -r -u 1001 appuser
USER appuser

EXPOSE 8088
HEALTHCHECK --interval=10s --timeout=3s CMD curl -f http://localhost:8088/health || exit 1
ENTRYPOINT ["java", "-jar", "app.jar"]
