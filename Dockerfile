# Use official Python runtime as base image
FROM python:3.14-slim

# Set working directory
WORKDIR /app

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install system dependencies (nginx for rate limiting)
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    curl \
    nginx \
    gettext-base \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ ./app/
COPY config/ ./config/
COPY data/ ./data/
COPY middleware/ ./middleware/
COPY schemas/ ./schemas/
COPY service/ ./service/
COPY static/ ./static/
COPY utils/ ./utils/
COPY api-spec.yaml ./

# Copy nginx configuration template
COPY nginx.conf.template /etc/nginx/nginx.conf.template

# Create policies directory
RUN mkdir -p policies

# Create entrypoint script for nginx + app startup
RUN cat > /app/docker-entrypoint.sh << 'SCRIPT' && \
#!/bin/bash
set -e

# Process nginx config template with environment variables
echo "Processing nginx configuration with environment variables..."
mkdir -p /var/log/nginx
mkdir -p /var/run/nginx

# Use envsubst to process the nginx config
# If variables are not set, use defaults defined in the template
envsubst < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf

# Verify nginx config is valid
echo "Validating nginx configuration..."
nginx -t

# Start nginx in background
echo "Starting nginx..."
nginx -g "daemon off;" &
NGINX_PID=$!

# Give nginx time to start
sleep 2

# Switch to appuser for running the Python application
echo "Switching to appuser and starting application..."
exec su -s /bin/bash appuser -c "exec uvicorn app.main:app --host 127.0.0.1 --port 8003"

SCRIPT
RUN chmod +x /app/docker-entrypoint.sh

# Create non-root user for the Python application
RUN mkdir -p /var/log/nginx /var/run/nginx && \
    useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app && \
    chown -R appuser:appuser /var/log/nginx && \
    chown -R appuser:appuser /var/run/nginx && \
    chown -R appuser:appuser /etc/nginx/

# Expose port 80 for nginx (rate limiter) and 8003 for direct app access
EXPOSE 80 8003

# Health check - check nginx rate limiter
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -f http://localhost/health || exit 1

# Run the entrypoint script (container runs as root to allow nginx to bind to port 80)
# Nginx drops privileges to www-data, Python app runs as appuser
ENTRYPOINT ["/app/docker-entrypoint.sh"]
