FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[yaml]"

# Non-root: the tool only ever reads the source, but least privilege regardless.
RUN useradd --create-home wmk
USER wmk

ENTRYPOINT ["wmk"]
CMD ["--help"]
