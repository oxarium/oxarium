# The app that `oxa deploy` builds on the runner and pushes to the server's own registry (registry.sh):
# a layer of LAYER_MB of random bytes (they do not compress), a small layer that differs per SALT,
# and a page that also says, from inside its sandbox, which addresses answer (ports.sh).
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ARG LAYER_MB=300
RUN head -c "${LAYER_MB}M" /dev/urandom > /layer.bin
ARG SALT=one
RUN echo "$SALT" > /salt && head -c 4M /dev/urandom > /salt.bin
COPY app.py /app/app.py
USER 65532:65532
CMD ["python3", "/app/app.py"]
