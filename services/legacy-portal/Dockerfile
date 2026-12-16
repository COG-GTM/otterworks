# LEGACY: Java 11 (target: Java 17+). Maven build, matching the legacy Java enterprise pattern.
# NOTE: legacy-portal deploys to a VM / on-prem host today (see docker-compose.onprem.yml,
# scripts/run-onprem.sh, deploy/legacy-portal.service). It is intentionally NOT on the Helm/EKS
# deploy path — it is the rehost / decomposition "before" state.
FROM maven:3.9-eclipse-temurin-11 AS builder

WORKDIR /app
COPY pom.xml .
# Download dependencies first for Docker layer caching.
RUN mvn -B dependency:go-offline

COPY src/ src/
RUN mvn -B package -DskipTests

# Runtime is JRE 25 for its post-quantum TLS key exchange; the build still targets Java 11.
FROM eclipse-temurin:25-jre-jammy
# JSSE in JDK 25 offers the X25519MLKEM768 (ML-KEM hybrid) group. Prefer it for
# every outbound TLS connection, with secp384r1 as the classical fallback and
# secp256r1 last for servers that offer nothing else (Postgres' default
# ssl_ecdh_curve is prime256v1). JDK_JAVA_OPTIONS also reaches `java` commands
# that override the ENTRYPOINT (e.g. Helm CronJobs).
ENV JDK_JAVA_OPTIONS="-Djdk.tls.namedGroups=X25519MLKEM768,secp384r1,secp256r1"

RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /app/target/legacy-portal.jar app.jar

RUN useradd -r -u 1001 appuser
USER appuser

EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8095/health || exit 1

ENTRYPOINT ["java", "-jar", "app.jar"]
