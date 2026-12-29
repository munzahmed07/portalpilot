# Playwright's official image ships Chromium and its system libraries.
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PYTHONUNBUFFERED=1 PP_HEADLESS=1
# Default: the PortalPilot web app. The compose file also runs the mock portal from this image.
EXPOSE 8000
CMD ["uvicorn", "api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
