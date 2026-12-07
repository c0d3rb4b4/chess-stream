FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates dbus-daemon fonts-dejavu-core fonts-liberation tzdata \
    python3 chromium xvfb openbox x11-utils ffmpeg pulseaudio pulseaudio-utils fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*
ARG STREAM_UID=1000
RUN useradd --create-home --uid "$STREAM_UID" streamer && \
    install -d -o streamer -g streamer -m 700 /tmp/chess-runtime && \
    install -d -m 1777 /tmp/.X11-unix && install -d -o streamer -g streamer /recordings
ENV XDG_RUNTIME_DIR=/tmp/chess-runtime HOME=/home/streamer \
    CHESS_CAPTURE_BACKEND=x11 CHESS_CONFIG_DIR=/settings PYTHONUNBUFFERED=1
COPY chess-stream.py chess-metadata.py chess-stream.example.json /app/
COPY container/container_capture.py /app/
COPY container/start /app/start
# The classic builder preserves host checkout modes, including 0700/0600.
RUN chmod 0755 /app /app/start && chmod 0644 /app/*.py /app/chess-stream.example.json
WORKDIR /recordings
USER streamer
ENTRYPOINT ["/app/start"]
CMD ["live"]
