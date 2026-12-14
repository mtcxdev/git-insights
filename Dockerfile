FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY web/package*.json ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY web/ ./
COPY cloudflare/report-document.mjs cloudflare/report-document.d.mts /cloudflare/
RUN npm run build

FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN groupadd -g 10001 gi && useradd -u 10001 -g gi -M -s /usr/sbin/nologin gi
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/

FROM base AS api
RUN pip install --no-cache-dir '.[server,deploy]' && mkdir /data && chown 10001:10001 /data
COPY --from=web /build/dist/ /app/web/
USER 10001:10001
EXPOSE 8080
CMD ["python","-m","git_insights.service"]

FROM base AS runner
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir .
USER 10001:10001
CMD ["python","-m","git_insights.runner_service"]
