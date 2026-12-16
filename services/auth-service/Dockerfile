FROM gradle:8.6-jdk17 AS builder

WORKDIR /app
COPY build.gradle settings.gradle gradle-init.gradle ./
COPY gradle ./gradle
RUN gradle dependencies --no-daemon --init-script gradle-init.gradle || true

COPY src ./src
RUN gradle bootJar --no-daemon --init-script gradle-init.gradle

FROM eclipse-temurin:25-jre-jammy
# JSSE in JDK 25 offers the X25519MLKEM768 (ML-KEM hybrid) group. Prefer it for
# every outbound TLS connection, with secp384r1 as the classical fallback and
# secp256r1 last for servers that offer nothing else (Postgres' default
# ssl_ecdh_curve is prime256v1). JDK_JAVA_OPTIONS also reaches `java` commands
# that override the ENTRYPOINT (e.g. Helm CronJobs).
ENV JDK_JAVA_OPTIONS="-Djdk.tls.namedGroups=X25519MLKEM768,secp384r1,secp256r1"
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app/build/libs/*.jar app.jar

RUN useradd -r -u 1001 appuser
USER appuser

EXPOSE 8081
HEALTHCHECK --interval=15s --timeout=5s CMD curl -f http://localhost:8081/health || exit 1
ENTRYPOINT ["java", "-jar", "app.jar"]
