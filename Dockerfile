# SafeResolve runtime image: Python 3.13 on Debian slim with the pinned dependencies.
# The project folder is mounted at /app at run time (compose.yaml), so code edits need no rebuild;
# only a change to the requirements files does.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements-docker.txt ./
RUN pip install --no-deps -r requirements-docker.txt

# Run as an unprivileged user, never root.
RUN useradd --create-home sr
USER sr

CMD ["python", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"]
