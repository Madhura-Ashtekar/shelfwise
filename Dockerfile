# Single-container build for hosting (Render): FastAPI serves both the API and the built
# frontend from one origin. docker-compose.yml keeps the three-container layout for local use.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STATIC_DIR=/app/static
WORKDIR /app

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ .
COPY --from=web /web/dist ./static

# Run as an unprivileged user.
RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000
CMD ["sh", "start.sh"]
