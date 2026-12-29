# For from_compose.py: one step of this build needs 900 MiB at once.
FROM python:3.14-alpine
RUN python3 -c 'held = bytearray(900 << 20); held[::4096] = b"x" * len(held[::4096])'
RUN mkdir /page && echo '<!doctype html><title>Built with 900 MiB</title>' >/page/index.html
EXPOSE 8080
CMD ["python3", "-m", "http.server", "8080", "--directory", "/page"]
