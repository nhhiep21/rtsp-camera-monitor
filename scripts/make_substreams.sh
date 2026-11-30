#!/usr/bin/env bash
# Make a 640x360 copy of every sample video, like the low-resolution second stream that IP
# cameras offer for multi-camera grids (a "sub-stream"): H.264 Main, 30 fps, a keyframe
# every second, about 800 kbit/s, no audio. rtsp-sim publishes them as camNN_sub.
#
#   scripts/make_substreams.sh [video folder]      (default: videos; `make substreams`)
set -euo pipefail

src=${1:-videos}
out="$src/sub"
mkdir -p "$out"
for video in "$src"/*.mp4; do
  target="$out/$(basename "$video")"
  [ -s "$target" ] && continue  # already made
  echo "sub-stream of $(basename "$video")"
  ffmpeg -hide_banner -loglevel error -nostdin -y -i "$video" -map 0:v:0 \
    -vf "scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30" \
    -c:v libx264 -preset veryfast -profile:v main -pix_fmt yuv420p \
    -g 30 -keyint_min 30 -sc_threshold 0 -bf 0 \
    -b:v 800k -maxrate 1M -bufsize 2M -an "$target.part.mp4"
  mv "$target.part.mp4" "$target"  # never leave a half-written file behind
done
