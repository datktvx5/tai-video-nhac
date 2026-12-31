FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "yt-dlp[default]"
RUN curl -fsSL -o /tmp/deno.zip https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip \
    && unzip -o /tmp/deno.zip -d /usr/local/bin && rm /tmp/deno.zip
WORKDIR /app
COPY app.py index.html ./
RUN mkdir -p tai-ve
ENV HOST=0.0.0.0 PORT=10000
EXPOSE 10000
CMD ["python", "app.py", "--no-browser"]
