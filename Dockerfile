# DrugMule server: docker run -p 8765:8765 -v drugmule:/data ghcr.io/<you>/drugmule
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY drugmule ./drugmule
RUN pip install --no-cache-dir . certifi
ENV DRUGMULE_DB=/data/drugmule.db
VOLUME /data
EXPOSE 8765
# Fetch this week's database on start (keeps the old one if offline), then serve.
CMD ["sh", "-c", "drugmule update || true; exec drugmule serve --host 0.0.0.0 --no-browser"]
