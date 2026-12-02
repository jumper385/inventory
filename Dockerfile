FROM python:3.12-slim

# opencv-python needs libGL and glib even for server-side decode only;
# libusb lets brother_ql's pyusb backend work if a printer is passed through
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libusb-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py ./
COPY core/ core/
COPY flows/ flows/
COPY frontend/ frontend/
COPY scripts/ scripts/

# SQLite lives on a mounted volume; the parent dir must exist before startup
ENV INVENTORY_DB=/data/inventory.sqlite3
RUN mkdir -p /data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
