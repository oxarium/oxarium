# The project's own code in the test of what is added to a project (addons.py).
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
RUN pip install --no-cache-dir 'pika==1.5.2' 'pymongo==4.20.3' 'pymysql[rsa]==1.2.4' 'redis==8.2.1'
COPY client.py /app/client.py
USER 65532:65532
CMD ["python3", "-u", "/app/client.py"]
