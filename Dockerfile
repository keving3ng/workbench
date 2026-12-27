FROM python:3.13-alpine
LABEL org.opencontainers.image.vendor="keg"
WORKDIR /app
COPY workbench ./workbench
COPY docs/agent-loop.md ./docs/agent-loop.md
COPY scripts/backup.py ./scripts/backup.py
COPY scripts/okr_github.py scripts/okr_collect.py ./scripts/
RUN addgroup -g 1000 workbench && adduser -D -u 1000 -G workbench workbench && mkdir /data && chown workbench:workbench /data
USER 1000:1000
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=8402 DATA_DIR=/data
ENV WORKBENCH_STRICT_SCHEMA=comments
EXPOSE 8402
CMD ["python", "-m", "workbench"]
