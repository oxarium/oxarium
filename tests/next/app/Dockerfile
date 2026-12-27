# The app of commands.sh: a page, and a shell to start commands in. The broken build of it answers for 30 s and ends.
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ARG BROKEN=
ENV BROKEN=$BROKEN
COPY app.py /app/app.py
USER 65532:65532
CMD ["python3", "/app/app.py"]
