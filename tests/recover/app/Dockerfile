# The recover gate's app: what it answers proves its database's rows and its secret variable came back.
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
RUN pip install --no-cache-dir 'psycopg[binary]==3.3.11'
COPY app.py /app/app.py
USER 65532:65532
CMD ["python3", "/app/app.py"]
