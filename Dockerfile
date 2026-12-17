FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY setter ./setter
ENV SETTER_DB=/data/setter.db
VOLUME /data
EXPOSE 8000
# Needs GHL_TOKEN, GHL_LOCATION_ID, GHL_CALENDAR_ID, WEBHOOK_SECRET and the Vapi or Retell variables (see .env.example)
CMD ["uvicorn", "setter.app:app", "--host", "0.0.0.0", "--port", "8000"]
