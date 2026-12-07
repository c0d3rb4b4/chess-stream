FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates dbus-daemon fonts-dejavu-core fonts-liberation tzdata \
    python3 python3-gi gir1.2-gstreamer-1.0 python3-gst-1.0 \
    gstreamer1.0-wpe gstreamer1.0-gl gstreamer1.0-tools \
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
    gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-pulseaudio \
    pulseaudio pulseaudio-utils libgles2 libegl-mesa0 libgl1-mesa-dri \
    && rm -rf /var/lib/apt/lists/*
ARG STREAM_UID=1000
RUN useradd --create-home --uid "$STREAM_UID" streamer && \
    install -d -o streamer -g streamer -m 700 /tmp/chess-runtime && \
    install -d -o streamer -g streamer /recordings
ENV XDG_RUNTIME_DIR=/tmp/chess-runtime HOME=/home/streamer \
    CHESS_CONFIG_DIR=/settings PYTHONUNBUFFERED=1
COPY chess-stream.py chess-metadata.py chess-stream.example.json /app/
COPY container/start /app/start
WORKDIR /recordings
USER streamer
ENTRYPOINT ["/app/start"]
CMD ["live"]
