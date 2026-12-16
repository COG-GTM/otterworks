# LEGACY: Uses JDK 8 (target: JDK 17+ or 21+)
# Maven build instead of Gradle (matches legacy Java enterprise pattern)
FROM maven:3.8.7-eclipse-temurin-8 AS builder

WORKDIR /app
COPY pom.xml .
# Download dependencies first for Docker layer caching
RUN mvn dependency:go-offline -B

COPY src/ src/
RUN mvn package -DskipTests -B

# Runtime is JRE 25 for its post-quantum TLS key exchange; the build still targets Java 8.
FROM eclipse-temurin:25-jre-jammy
# JSSE in JDK 25 offers the X25519MLKEM768 (ML-KEM hybrid) group. Prefer it for
# every outbound TLS connection, with secp384r1 as the classical fallback and
# secp256r1 last for servers that offer nothing else (Postgres' default
# ssl_ecdh_curve is prime256v1). JDK_JAVA_OPTIONS also reaches `java` commands
# that override the ENTRYPOINT (e.g. Helm CronJobs).
ENV JDK_JAVA_OPTIONS="-Djdk.tls.namedGroups=X25519MLKEM768,secp384r1,secp256r1"

RUN apt-get update && apt-get install -y curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN mkdir -p /tmp/reports

COPY --from=builder /app/target/report-service.jar app.jar

RUN useradd -r -u 1001 appuser && chown appuser:appuser /tmp/reports
USER appuser

EXPOSE 8091

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -f http://localhost:8091/health || exit 1

ENTRYPOINT ["java", "-jar", "app.jar"]
