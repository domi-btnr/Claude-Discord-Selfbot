FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app

# pdftoppm lets the Read tool render PDF page ranges (PDFs over 10 pages).
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# The Claude Code CLI ships inside the claude-agent-sdk wheel.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# ~/.claude holds the sessions (named volume). Every SDK call uses the same
# working directory, otherwise resume would not find them.
RUN mkdir -p /home/app/.claude /home/app/workdir /home/app/files \
    && chown -R app:app /home/app

USER app

ENV HOME=/home/app \
    CLAUDE_CONFIG_DIR=/home/app/.claude \
    CLAUDE_WORKDIR=/home/app/workdir \
    FILES_DIR=/home/app/files

CMD ["python", "main.py"]
