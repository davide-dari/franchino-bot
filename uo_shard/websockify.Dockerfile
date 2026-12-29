FROM python:3.13-slim-bookworm
RUN pip install --no-cache-dir websockify
ENTRYPOINT ["websockify"]
