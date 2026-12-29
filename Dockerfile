FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir . && useradd --create-home app && chown -R app /app
USER app
EXPOSE 8000
CMD ["amanat", "demo", "--host", "0.0.0.0"]
